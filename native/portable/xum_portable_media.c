// Cross-Platform Portable GPU/Codec/Pixel C11 Bridge for xum (macOS + Linux + Windows).
// Zero hard-linked external libraries; discovers Vulkan, D3D12, VA-API, CUDA/NVENC,
// Media Foundation, and libavcodec lazily at runtime via xum_dl_open.

#include "xum_platform.h"
#include "xum_portable_abi.h"

#if defined(__clang__)
  #pragma STDC FP_CONTRACT OFF
#endif

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#if XUM_OS_WINDOWS
  #include <io.h>
  #include <fcntl.h>
#else
  #include <errno.h>
  #include <unistd.h>
#endif

#if defined(__aarch64__) || defined(_M_ARM64)
  #include <arm_neon.h>
  #define XUM_HAVE_NEON 1
  #define XUM_HAVE_SSE2 0
#elif defined(__x86_64__) || defined(_M_X64) || defined(__SSE2__)
  #include <emmintrin.h>
  #define XUM_HAVE_NEON 0
  #define XUM_HAVE_SSE2 1
#else
  #define XUM_HAVE_NEON 0
  #define XUM_HAVE_SSE2 0
#endif

// ===================== Persistent C11 Worker Pool =====================

#define XUM_POOL_MAX_WORKERS 7

typedef struct {
    xum_mutex_t lock;
    xum_cond_t  work_cv;
    xum_cond_t  done_cv;
    xum_thread_t workers[XUM_POOL_MAX_WORKERS];
    int         num_workers;
    int         busy;
    int         shutdown;
    uint64_t    gen;
    int         active_workers;
    xum_parallel_fn fn;
    void       *ctx;
    int64_t     total;
    int64_t     next;
    int64_t     chunk;
} XumPortPool;

static XumPortPool g_pool;
static xum_once_t g_pool_once = XUM_ONCE_INIT;
static _Thread_local int tls_in_worker = 0;
static _Thread_local int tls_mt_disabled = 0;

void xum_port_set_mt_disabled(int disabled) {
    tls_mt_disabled = disabled ? 1 : 0;
}

static void *pool_worker_main(void *arg) {
    (void)arg;
    tls_in_worker = 1;
    uint64_t my_gen = 0;

    xum_mutex_lock(&g_pool.lock);
    while (1) {
        while (!g_pool.shutdown && g_pool.gen == my_gen) {
            xum_cond_wait(&g_pool.work_cv, &g_pool.lock);
        }
        if (g_pool.shutdown) {
            break;
        }
        my_gen = g_pool.gen;
        while (1) {
            int64_t s = g_pool.next;
            if (s >= g_pool.total) break;
            int64_t e = s + g_pool.chunk;
            if (e > g_pool.total) e = g_pool.total;
            g_pool.next = e;
            xum_parallel_fn wfn = g_pool.fn;
            void *wctx = g_pool.ctx;
            xum_mutex_unlock(&g_pool.lock);
            wfn(s, e, wctx);
            xum_mutex_lock(&g_pool.lock);
        }
        g_pool.active_workers--;
        if (g_pool.active_workers == 0) {
            xum_cond_signal(&g_pool.done_cv);
        }
    }
    xum_mutex_unlock(&g_pool.lock);
    return NULL;
}

static void pool_init_once(void) {
    memset(&g_pool, 0, sizeof(g_pool));
    xum_mutex_init(&g_pool.lock);
    xum_cond_init(&g_pool.work_cv);
    xum_cond_init(&g_pool.done_cv);

    int cpus = xum_cpu_count();
    if (cpus > 8) cpus = 8;
    int target_workers = (cpus > 1) ? (cpus - 1) : 0;
    if (target_workers > XUM_POOL_MAX_WORKERS) target_workers = XUM_POOL_MAX_WORKERS;

    for (int i = 0; i < target_workers; i++) {
        if (xum_thread_create(&g_pool.workers[g_pool.num_workers], pool_worker_main, NULL) == 0) {
            g_pool.num_workers++;
        } else {
            break;
        }
    }
}

void xum_port_parallel_for(int64_t count, int64_t min_chunk, xum_parallel_fn fn, void *ctx) {
    if (!fn || count <= 0) return;
    if (min_chunk <= 0) min_chunk = 1;
    if (count < min_chunk * 2 || tls_in_worker || tls_mt_disabled) {
        fn(0, count, ctx);
        return;
    }

    xum_call_once(&g_pool_once, pool_init_once);
    if (g_pool.num_workers <= 0) {
        fn(0, count, ctx);
        return;
    }

    int64_t target_chunks = (int64_t)(g_pool.num_workers + 1) * 4;
    int64_t chunk_sz = count / target_chunks;
    if (chunk_sz < min_chunk) chunk_sz = min_chunk;

    xum_mutex_lock(&g_pool.lock);
    if (g_pool.busy || g_pool.num_workers <= 0) {
        xum_mutex_unlock(&g_pool.lock);
        fn(0, count, ctx);
        return;
    }

    g_pool.busy = 1;
    g_pool.fn = fn;
    g_pool.ctx = ctx;
    g_pool.total = count;
    g_pool.next = 0;
    g_pool.chunk = chunk_sz;
    g_pool.active_workers = g_pool.num_workers;
    g_pool.gen++;
    xum_cond_broadcast(&g_pool.work_cv);

    while (1) {
        int64_t s = g_pool.next;
        if (s >= g_pool.total) break;
        int64_t e = s + g_pool.chunk;
        if (e > g_pool.total) e = g_pool.total;
        g_pool.next = e;
        xum_mutex_unlock(&g_pool.lock);
        fn(s, e, ctx);
        xum_mutex_lock(&g_pool.lock);
    }

    while (g_pool.active_workers > 0) {
        xum_cond_wait(&g_pool.done_cv, &g_pool.lock);
    }
    g_pool.busy = 0;
    xum_mutex_unlock(&g_pool.lock);
}

// ===================== Capability Bitmask Constants =====================

#define XUM_PORT_CAP_VULKAN           (1LL << 0)
#define XUM_PORT_CAP_D3D12            (1LL << 1)
#define XUM_PORT_CAP_VAAPI            (1LL << 2)
#define XUM_PORT_CAP_CUDA             (1LL << 3)
#define XUM_PORT_CAP_MEDIA_FOUNDATION (1LL << 4)
#define XUM_PORT_CAP_LIBAVCODEC       (1LL << 5)

// ===================== Minimal Inline Vulkan 1.0 C ABI =====================

#if defined(_WIN32) && !defined(_WIN64)
  #define XUM_VKAPI_CALL __stdcall
#else
  #define XUM_VKAPI_CALL
#endif

#define XUM_VK_SUCCESS                                      0
#define XUM_VK_ERROR_INCOMPATIBLE_DRIVER                    (-9)
#define XUM_VK_STRUCTURE_TYPE_APPLICATION_INFO              0u
#define XUM_VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO          1u
#define XUM_VK_API_VERSION_1_0                              (1u << 22)
#define XUM_VK_INSTANCE_CREATE_ENUMERATE_PORTABILITY_KHR    1u
#define XUM_VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU          1u
#define XUM_VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU            2u

typedef void *XumVkInstance;
typedef void *XumVkPhysicalDevice;

typedef struct {
    uint32_t    sType;
    const void *pNext;
    const char *pApplicationName;
    uint32_t    applicationVersion;
    const char *pEngineName;
    uint32_t    engineVersion;
    uint32_t    apiVersion;
} XumVkApplicationInfo;

typedef struct {
    uint32_t                    sType;
    const void                 *pNext;
    uint32_t                    flags;
    const XumVkApplicationInfo *pApplicationInfo;
    uint32_t                    enabledLayerCount;
    const char *const          *ppEnabledLayerNames;
    uint32_t                    enabledExtensionCount;
    const char *const          *ppEnabledExtensionNames;
} XumVkInstanceCreateInfo;

// Exact Vulkan 1.0 VkPhysicalDeviceProperties header layout:
// deviceName[256] begins at byte offset 20 after 5 x uint32_t fields.
// Trailing pad[2048] guarantees total size > 2300 bytes (>= 1024) for limits + sparseProperties.
typedef struct {
    uint32_t apiVersion;
    uint32_t driverVersion;
    uint32_t vendorID;
    uint32_t deviceID;
    uint32_t deviceType;
    char     deviceName[256];
    uint8_t  pad[2048];
} XumVkPhysicalDeviceProperties;

_Static_assert(offsetof(XumVkPhysicalDeviceProperties, deviceName) == 20,
               "VkPhysicalDeviceProperties.deviceName must be at offset 20");
_Static_assert(sizeof(XumVkPhysicalDeviceProperties) >= 1024,
               "VkPhysicalDeviceProperties buffer must be >= 1024 bytes");

typedef int32_t (XUM_VKAPI_CALL *fn_vkCreateInstance)(
    const XumVkInstanceCreateInfo *pCreateInfo,
    const void *pAllocator,
    XumVkInstance *pInstance);
typedef int32_t (XUM_VKAPI_CALL *fn_vkEnumeratePhysicalDevices)(
    XumVkInstance instance,
    uint32_t *pPhysicalDeviceCount,
    XumVkPhysicalDevice *pPhysicalDevices);
typedef void (XUM_VKAPI_CALL *fn_vkGetPhysicalDeviceProperties)(
    XumVkPhysicalDevice physicalDevice,
    XumVkPhysicalDeviceProperties *pProperties);
typedef void (XUM_VKAPI_CALL *fn_vkDestroyInstance)(
    XumVkInstance instance,
    const void *pAllocator);

// ===================== Thread-Safe Runtime Hardware Probe =====================

typedef struct {
    int64_t caps;
    char    vulkan_gpu_name[256];
} XumPortProbeState;

static XumPortProbeState g_port;
static xum_once_t g_port_once = XUM_ONCE_INIT;

static void probe_vulkan_device_name(xum_dl_t vk_lib) {
    fn_vkCreateInstance pCreateInstance = NULL;
    fn_vkEnumeratePhysicalDevices pEnumDevices = NULL;
    fn_vkGetPhysicalDeviceProperties pGetProps = NULL;
    fn_vkDestroyInstance pDestroyInstance = NULL;
    {
        void *s0 = xum_dl_sym(vk_lib, "vkCreateInstance");
        void *s1 = xum_dl_sym(vk_lib, "vkEnumeratePhysicalDevices");
        void *s2 = xum_dl_sym(vk_lib, "vkGetPhysicalDeviceProperties");
        void *s3 = xum_dl_sym(vk_lib, "vkDestroyInstance");
        memcpy(&pCreateInstance, &s0, sizeof(pCreateInstance));
        memcpy(&pEnumDevices, &s1, sizeof(pEnumDevices));
        memcpy(&pGetProps, &s2, sizeof(pGetProps));
        memcpy(&pDestroyInstance, &s3, sizeof(pDestroyInstance));
    }

    if (!pCreateInstance || !pEnumDevices || !pGetProps || !pDestroyInstance) {
        return;
    }

    XumVkApplicationInfo app;
    memset(&app, 0, sizeof(app));
    app.sType = XUM_VK_STRUCTURE_TYPE_APPLICATION_INFO;
    app.pApplicationName = "xum";
    app.applicationVersion = 1;
    app.pEngineName = "xum-portable";
    app.engineVersion = 1;
    app.apiVersion = XUM_VK_API_VERSION_1_0;

    XumVkInstanceCreateInfo ci;
    memset(&ci, 0, sizeof(ci));
    ci.sType = XUM_VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO;
    ci.pApplicationInfo = &app;

    XumVkInstance inst = NULL;
    int32_t res = pCreateInstance(&ci, NULL, &inst);

#if defined(__APPLE__)
    if (res == XUM_VK_ERROR_INCOMPATIBLE_DRIVER || (res != XUM_VK_SUCCESS && !inst)) {
        static const char *const kPortabilityExt = "VK_KHR_portability_enumeration";
        ci.flags = XUM_VK_INSTANCE_CREATE_ENUMERATE_PORTABILITY_KHR;
        ci.enabledExtensionCount = 1;
        ci.ppEnabledExtensionNames = &kPortabilityExt;
        inst = NULL;
        res = pCreateInstance(&ci, NULL, &inst);
    }
#endif

    if (res != XUM_VK_SUCCESS || !inst) {
        return;
    }

    uint32_t dev_count = 0;
    if (pEnumDevices(inst, &dev_count, NULL) == XUM_VK_SUCCESS && dev_count > 0) {
        if (dev_count > 16) dev_count = 16;
        XumVkPhysicalDevice devs[16];
        memset(devs, 0, sizeof(devs));
        if (pEnumDevices(inst, &dev_count, devs) == XUM_VK_SUCCESS && dev_count > 0) {
            int best_score = -1;
            char best_name[256];
            best_name[0] = '\0';

            for (uint32_t i = 0; i < dev_count; i++) {
                if (!devs[i]) continue;
                XumVkPhysicalDeviceProperties props;
                memset(&props, 0, sizeof(props));
                pGetProps(devs[i], &props);
                props.deviceName[sizeof(props.deviceName) - 1] = '\0';
                if (props.deviceName[0] == '\0') continue;

                int score = 0;
                if (props.deviceType == XUM_VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU) {
                    score = 3;
                } else if (props.deviceType == XUM_VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU) {
                    score = 2;
                } else {
                    score = 1;
                }
                if (score > best_score) {
                    best_score = score;
                    memcpy(best_name, props.deviceName, sizeof(best_name));
                    best_name[sizeof(best_name) - 1] = '\0';
                }
            }

            if (best_name[0] != '\0') {
                memcpy(g_port.vulkan_gpu_name, best_name, sizeof(g_port.vulkan_gpu_name));
                g_port.vulkan_gpu_name[sizeof(g_port.vulkan_gpu_name) - 1] = '\0';
            }
        }
    }

    pDestroyInstance(inst, NULL);
}

static void probe_hw_once(void) {
    int64_t caps = 0;

    // bit 0 (1): Vulkan GPU compute
    {
        static const char *const kVulkanCands[] = {
        #if XUM_OS_WINDOWS
            "vulkan-1.dll",
        #elif defined(__APPLE__)
            "/opt/homebrew/lib/libMoltenVK.dylib",
            "/usr/local/lib/libMoltenVK.dylib",
            "libMoltenVK.dylib",
            "/opt/homebrew/lib/libvulkan.1.dylib",
            "/usr/local/lib/libvulkan.1.dylib",
            "libvulkan.1.dylib",
            "libvulkan.dylib",
        #else
            "libvulkan.so.1",
            "libvulkan.so",
        #endif
            NULL
        };
        xum_dl_t vk = xum_dl_open_candidates(kVulkanCands);
        if (vk) {
            caps |= XUM_PORT_CAP_VULKAN;
            probe_vulkan_device_name(vk);
            xum_dl_close(vk);
        }
    }

    // bit 1 (2): Direct3D 12 / DXGI (Windows)
#if XUM_OS_WINDOWS
    {
        xum_dl_t d3d12 = xum_dl_open("d3d12.dll");
        xum_dl_t dxgi = xum_dl_open("dxgi.dll");
        if (d3d12 && dxgi) {
            caps |= XUM_PORT_CAP_D3D12;
        }
        if (dxgi) xum_dl_close(dxgi);
        if (d3d12) xum_dl_close(d3d12);
    }
#endif

    // bit 2 (4): VA-API hardware codec (Linux)
#if !XUM_OS_WINDOWS && !defined(__APPLE__)
    {
        static const char *const kVaCands[] = {
            "libva.so.2",
            "libva.so",
            NULL
        };
        xum_dl_t va = xum_dl_open_candidates(kVaCands);
        if (va) {
            caps |= XUM_PORT_CAP_VAAPI;
            xum_dl_close(va);
        }
    }
#endif

    // bit 3 (8): NVIDIA CUDA / NVENC
#if XUM_OS_WINDOWS
    {
        xum_dl_t cuda = xum_dl_open("nvcuda.dll");
        if (cuda) {
            caps |= XUM_PORT_CAP_CUDA;
            xum_dl_close(cuda);
        }
    }
#elif !defined(__APPLE__)
    {
        static const char *const kCudaCands[] = {
            "libcuda.so.1",
            "libnvidia-encode.so.1",
            NULL
        };
        xum_dl_t cuda = xum_dl_open_candidates(kCudaCands);
        if (cuda) {
            caps |= XUM_PORT_CAP_CUDA;
            xum_dl_close(cuda);
        }
    }
#endif

    // bit 4 (16): Windows Media Foundation
#if XUM_OS_WINDOWS
    {
        xum_dl_t mf = xum_dl_open("mfplat.dll");
        if (mf) {
            caps |= XUM_PORT_CAP_MEDIA_FOUNDATION;
            xum_dl_close(mf);
        }
    }
#endif

    // bit 5 (32): libavcodec dynamic runtime
    {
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
        xum_dl_t avc = xum_dl_open_candidates(kAvcodecCands);
        if (avc) {
            caps |= XUM_PORT_CAP_LIBAVCODEC;
            xum_dl_close(avc);
        }
    }

    g_port.caps = caps;
}

static const char *select_gpu_name(void) {
    if (g_port.vulkan_gpu_name[0] != '\0') {
        return g_port.vulkan_gpu_name;
    }
#if XUM_OS_WINDOWS
    if (g_port.caps & XUM_PORT_CAP_D3D12) {
        return "d3d12-dxgi";
    }
#endif
    return "cpu-simd";
}

static size_t json_escape_str(const char *src, char *dst, size_t cap) {
    if (!dst || cap == 0) return 0;
    if (!src) {
        dst[0] = '\0';
        return 0;
    }
    size_t pos = 0;
    for (size_t i = 0; src[i] != '\0'; i++) {
        unsigned char c = (unsigned char)src[i];
        if (c == '"' || c == '\\') {
            if (pos + 2 >= cap) break;
            dst[pos++] = '\\';
            dst[pos++] = (char)c;
        } else if (c == '\n') {
            if (pos + 2 >= cap) break;
            dst[pos++] = '\\';
            dst[pos++] = 'n';
        } else if (c == '\r') {
            if (pos + 2 >= cap) break;
            dst[pos++] = '\\';
            dst[pos++] = 'r';
        } else if (c == '\t') {
            if (pos + 2 >= cap) break;
            dst[pos++] = '\\';
            dst[pos++] = 't';
        } else if (c < 0x20) {
            if (pos + 6 >= cap) break;
            int n = snprintf(dst + pos, cap - pos, "\\u%04x", (unsigned)c);
            if (n <= 0 || pos + (size_t)n >= cap) break;
            pos += (size_t)n;
        } else {
            if (pos + 1 >= cap) break;
            dst[pos++] = (char)c;
        }
    }
    dst[pos] = '\0';
    return pos;
}

// ===================== Exported Capability & Probe ABI =====================

XUM_EXPORT int64_t xum_port_available(void) {
    return 1;
}

XUM_EXPORT int64_t xum_port_hw_caps(void) {
    xum_call_once(&g_port_once, probe_hw_once);
    return g_port.caps;
}

XUM_EXPORT int64_t xum_port_gpu_name(char *out_buf, int64_t cap) {
    xum_call_once(&g_port_once, probe_hw_once);
    if (!out_buf || cap <= 0) return 0;
    const char *name = select_gpu_name();
    size_t len = strlen(name);
    size_t max_copy = (size_t)(cap - 1);
    if (len > max_copy) len = max_copy;
    if (len > 0) memcpy(out_buf, name, len);
    out_buf[len] = '\0';
    return (int64_t)len;
}

XUM_EXPORT int64_t xum_port_img_caps(void);

XUM_EXPORT int64_t xum_port_probe_json(char *out_json, int64_t cap) {
    xum_call_once(&g_port_once, probe_hw_once);
    if (!out_json || cap <= 1) return -1;

#if defined(__APPLE__)
    const char *os_str = "macos";
#elif XUM_OS_WINDOWS
    const char *os_str = "windows";
#else
    const char *os_str = "linux";
#endif

#if defined(__aarch64__) || defined(_M_ARM64)
    const char *arch_str = "arm64";
#elif defined(__x86_64__) || defined(_M_X64)
    const char *arch_str = "x64";
#else
    const char *arch_str = "unknown";
#endif

    char gpu_esc[512];
    json_escape_str(select_gpu_name(), gpu_esc, sizeof(gpu_esc));

    int64_t c = g_port.caps;
    int64_t ic = xum_port_img_caps();
    int n = snprintf(
        out_json, (size_t)cap,
        "{\"os\":\"%s\",\"arch\":\"%s\",\"caps\":%lld,"
        "\"vulkan\":%s,\"d3d12\":%s,\"vaapi\":%s,"
        "\"cuda\":%s,\"media_foundation\":%s,\"libavcodec\":%s,"
        "\"img_caps\":%lld,\"zlib_png\":%s,\"turbojpeg\":%s,\"avcodec_mjpeg\":%s,"
        "\"gpu_name\":\"%s\"}",
        os_str,
        arch_str,
        (long long)c,
        (c & XUM_PORT_CAP_VULKAN) ? "true" : "false",
        (c & XUM_PORT_CAP_D3D12) ? "true" : "false",
        (c & XUM_PORT_CAP_VAAPI) ? "true" : "false",
        (c & XUM_PORT_CAP_CUDA) ? "true" : "false",
        (c & XUM_PORT_CAP_MEDIA_FOUNDATION) ? "true" : "false",
        (c & XUM_PORT_CAP_LIBAVCODEC) ? "true" : "false",
        (long long)ic,
        (ic & (1LL << 0)) ? "true" : "false",
        (ic & (1LL << 1)) ? "true" : "false",
        (ic & (1LL << 2)) ? "true" : "false",
        gpu_esc);

    if (n < 0 || (int64_t)n >= cap) {
        out_json[cap - 1] = '\0';
        return -1;
    }
    return (int64_t)n;
}

// ===================== Portable C11 Bilinear RGB24 & Plane Resizer =====================

static inline uint8_t clamp_u8_f32(float v) {
    if (v <= 0.0f) return 0;
    if (v >= 255.0f) return 255;
    return (uint8_t)(v + 0.5f);
}

static inline uint8_t clamp_u8_i32(int32_t v) {
    if (v <= 0) return 0;
    if (v >= 255) return 255;
    return (uint8_t)v;
}

static inline uint8_t clamp_range_i32(int32_t v, int32_t lo, int32_t hi) {
    if (v <= lo) return (uint8_t)lo;
    if (v >= hi) return (uint8_t)hi;
    return (uint8_t)v;
}

static inline float clamp01_f32(float v) {
    if (v <= 0.0f) return 0.0f;
    if (v >= 1.0f) return 1.0f;
    return v;
}

typedef struct {
    const uint8_t *src;
    uint8_t       *dst;
    size_t         src_stride;
    size_t         dst_stride;
    int64_t        dst_w;
    int64_t        max_yi;
    double         scale_y;
    double         min_sy;
    double         max_sy;
    const int64_t *x0_tbl;
    const int64_t *x1_tbl;
    const uint16_t *fx_tbl;
} XumResampleCtx;

static void resample_rgb24_rows(int64_t y_start, int64_t y_end, void *vctx) {
    const XumResampleCtx *c = (const XumResampleCtx *)vctx;
    const int64_t dst_w = c->dst_w;
    const size_t src_stride = c->src_stride;
    const size_t dst_stride = c->dst_stride;
    const int64_t max_yi = c->max_yi;
    const double scale_y = c->scale_y;
    const double min_sy = c->min_sy;
    const double max_sy = c->max_sy;
    const int64_t *x0_tbl = c->x0_tbl;
    const int64_t *x1_tbl = c->x1_tbl;
    const uint16_t *fx_tbl = c->fx_tbl;

    for (int64_t dy = y_start; dy < y_end; dy++) {
        double sy = min_sy + ((double)dy + 0.5) * scale_y - 0.5;
        if (sy < min_sy) sy = min_sy;
        if (sy > max_sy) sy = max_sy;
        int64_t y0 = (int64_t)sy;
        int64_t y1 = (y0 < max_yi) ? (y0 + 1) : y0;
        const uint32_t fy1 = (uint32_t)((sy - (double)y0) * 256.0 + 0.5);
        const uint32_t fy0 = 256u - fy1;

        const uint8_t *row0 = c->src + (size_t)y0 * src_stride;
        const uint8_t *row1 = c->src + (size_t)y1 * src_stride;
        uint8_t *dst_row = c->dst + (size_t)dy * dst_stride;

        for (int64_t dx = 0; dx < dst_w; dx++) {
            const int64_t o0 = x0_tbl[dx];
            const int64_t o1 = x1_tbl[dx];
            const uint32_t fx1 = fx_tbl[dx];
            const uint32_t fx0 = 256u - fx1;

            const uint8_t *p00 = row0 + o0;
            const uint8_t *p01 = row0 + o1;
            const uint8_t *p10 = row1 + o0;
            const uint8_t *p11 = row1 + o1;

            uint8_t *out = dst_row + (size_t)dx * 3u;
            for (int ch = 0; ch < 3; ch++) {
                uint32_t top = (uint32_t)p00[ch] * fx0 + (uint32_t)p01[ch] * fx1;
                uint32_t bot = (uint32_t)p10[ch] * fx0 + (uint32_t)p11[ch] * fx1;
                out[ch] = (uint8_t)((top * fy0 + bot * fy1 + 32768u) >> 16);
            }
        }
    }
}

static int64_t port_rgb24_resample_rect(const uint8_t *src_rgb, int64_t src_w, int64_t src_h,
                                        int64_t cx, int64_t cy, int64_t cw, int64_t ch,
                                        uint8_t *dst_rgb, int64_t dst_w, int64_t dst_h) {
    if (cx == 0 && cy == 0 && cw == src_w && ch == src_h && src_w == dst_w && src_h == dst_h) {
        memcpy(dst_rgb, src_rgb, (size_t)src_w * (size_t)src_h * 3u);
        return 0;
    }

    int64_t  stack_x0[4096];
    int64_t  stack_x1[4096];
    uint16_t stack_fx[4096];
    int64_t  *x0_tbl = stack_x0;
    int64_t  *x1_tbl = stack_x1;
    uint16_t *fx_tbl = stack_fx;
    int heap_tbl = 0;

    if (dst_w > 4096) {
        x0_tbl = (int64_t *)malloc((size_t)dst_w * sizeof(int64_t));
        x1_tbl = (int64_t *)malloc((size_t)dst_w * sizeof(int64_t));
        fx_tbl = (uint16_t *)malloc((size_t)dst_w * sizeof(uint16_t));
        if (!x0_tbl || !x1_tbl || !fx_tbl) {
            free(x0_tbl);
            free(x1_tbl);
            free(fx_tbl);
            return -2;
        }
        heap_tbl = 1;
    }

    const double scale_x = (double)cw / (double)dst_w;
    const double min_sx = (double)cx;
    const double max_sx = (double)(cx + cw - 1);
    const int64_t max_xi = cx + cw - 1;

    for (int64_t dx = 0; dx < dst_w; dx++) {
        double sx = min_sx + ((double)dx + 0.5) * scale_x - 0.5;
        if (sx < min_sx) sx = min_sx;
        if (sx > max_sx) sx = max_sx;
        int64_t x0 = (int64_t)sx;
        int64_t x1 = (x0 < max_xi) ? (x0 + 1) : x0;
        x0_tbl[dx] = x0 * 3;
        x1_tbl[dx] = x1 * 3;
        fx_tbl[dx] = (uint16_t)((sx - (double)x0) * 256.0 + 0.5);
    }

    XumResampleCtx rctx;
    rctx.src = src_rgb;
    rctx.dst = dst_rgb;
    rctx.src_stride = (size_t)src_w * 3u;
    rctx.dst_stride = (size_t)dst_w * 3u;
    rctx.dst_w = dst_w;
    rctx.max_yi = cy + ch - 1;
    rctx.scale_y = (double)ch / (double)dst_h;
    rctx.min_sy = (double)cy;
    rctx.max_sy = (double)(cy + ch - 1);
    rctx.x0_tbl = x0_tbl;
    rctx.x1_tbl = x1_tbl;
    rctx.fx_tbl = fx_tbl;

    if (dst_w * dst_h >= 65536) {
        xum_port_parallel_for(dst_h, 16, resample_rgb24_rows, &rctx);
    } else {
        resample_rgb24_rows(0, dst_h, &rctx);
    }

    if (heap_tbl) {
        free(x0_tbl);
        free(x1_tbl);
        free(fx_tbl);
    }
    return 0;
}

static void resample_plane_u8_rows(int64_t y_start, int64_t y_end, void *vctx) {
    const XumResampleCtx *c = (const XumResampleCtx *)vctx;
    const int64_t dst_w = c->dst_w;
    const size_t src_stride = c->src_stride;
    const size_t dst_stride = c->dst_stride;
    const int64_t max_yi = c->max_yi;
    const double scale_y = c->scale_y;
    const double min_sy = c->min_sy;
    const double max_sy = c->max_sy;
    const int64_t *x0_tbl = c->x0_tbl;
    const int64_t *x1_tbl = c->x1_tbl;
    const uint16_t *fx_tbl = c->fx_tbl;

    for (int64_t dy = y_start; dy < y_end; dy++) {
        double sy = min_sy + ((double)dy + 0.5) * scale_y - 0.5;
        if (sy < min_sy) sy = min_sy;
        if (sy > max_sy) sy = max_sy;
        int64_t y0 = (int64_t)sy;
        int64_t y1 = (y0 < max_yi) ? (y0 + 1) : y0;
        const uint32_t fy1 = (uint32_t)((sy - (double)y0) * 256.0 + 0.5);
        const uint32_t fy0 = 256u - fy1;

        const uint8_t *row0 = c->src + (size_t)y0 * src_stride;
        const uint8_t *row1 = c->src + (size_t)y1 * src_stride;
        uint8_t *dst_row = c->dst + (size_t)dy * dst_stride;

        for (int64_t dx = 0; dx < dst_w; dx++) {
            const int64_t o0 = x0_tbl[dx];
            const int64_t o1 = x1_tbl[dx];
            const uint32_t fx1 = fx_tbl[dx];
            const uint32_t fx0 = 256u - fx1;

            uint32_t top = (uint32_t)row0[o0] * fx0 + (uint32_t)row0[o1] * fx1;
            uint32_t bot = (uint32_t)row1[o0] * fx0 + (uint32_t)row1[o1] * fx1;
            dst_row[dx] = (uint8_t)((top * fy0 + bot * fy1 + 32768u) >> 16);
        }
    }
}

void xum_port_plane_crop_scale_u8_mt(const uint8_t *src, int32_t src_w, int32_t src_h, int32_t src_stride,
                                     int32_t cx, int32_t cy, int32_t cw, int32_t ch,
                                     uint8_t *dst, int32_t dst_w, int32_t dst_h, int32_t dst_stride) {
    if (!src || !dst || src_w <= 0 || src_h <= 0 || dst_w <= 0 || dst_h <= 0 || cw <= 0 || ch <= 0) {
        return;
    }
    if (cx < 0) { cw += cx; cx = 0; }
    if (cy < 0) { ch += cy; cy = 0; }
    if (cx >= src_w) cx = src_w - 1;
    if (cy >= src_h) cy = src_h - 1;
    if (cw <= 0 || ch <= 0) return;
    if (cx + cw > src_w) cw = src_w - cx;
    if (cy + ch > src_h) ch = src_h - cy;
    if (cw <= 0 || ch <= 0) return;

    if (cw == dst_w && ch == dst_h) {
        if (cx == 0 && cy == 0 && src_stride == dst_stride && src_stride == dst_w && dst_h == src_h) {
            memcpy(dst, src, (size_t)dst_w * (size_t)dst_h);
        } else {
            for (int32_t dy = 0; dy < dst_h; dy++) {
                memcpy(dst + (ptrdiff_t)dy * (ptrdiff_t)dst_stride,
                       src + (ptrdiff_t)(cy + dy) * (ptrdiff_t)src_stride + cx,
                       (size_t)dst_w);
            }
        }
        return;
    }

    typedef struct {
        int32_t cx, cw, dst_w;
        int64_t x0[4096];
        int64_t x1[4096];
        uint16_t fx[4096];
    } XumPlaneScaleTblCache;
    static _Thread_local XumPlaneScaleTblCache tls_sc[2];
    static _Thread_local int tls_sc_valid[2] = {0, 0};
    static _Thread_local int tls_sc_next = 0;

    int64_t  *x0_tbl = NULL;
    int64_t  *x1_tbl = NULL;
    uint16_t *fx_tbl = NULL;
    int heap_tbl = 0;
    int cache_hit = 0;

    if (dst_w <= 4096) {
        for (int ci = 0; ci < 2; ci++) {
            if (tls_sc_valid[ci] && tls_sc[ci].cx == cx && tls_sc[ci].cw == cw && tls_sc[ci].dst_w == dst_w) {
                x0_tbl = tls_sc[ci].x0;
                x1_tbl = tls_sc[ci].x1;
                fx_tbl = tls_sc[ci].fx;
                cache_hit = 1;
                break;
            }
        }
        if (!cache_hit) {
            int slot = tls_sc_next;
            tls_sc_next ^= 1;
            tls_sc[slot].cx = cx;
            tls_sc[slot].cw = cw;
            tls_sc[slot].dst_w = dst_w;
            tls_sc_valid[slot] = 1;
            x0_tbl = tls_sc[slot].x0;
            x1_tbl = tls_sc[slot].x1;
            fx_tbl = tls_sc[slot].fx;
        }
    } else {
        x0_tbl = (int64_t *)malloc((size_t)dst_w * sizeof(int64_t));
        x1_tbl = (int64_t *)malloc((size_t)dst_w * sizeof(int64_t));
        fx_tbl = (uint16_t *)malloc((size_t)dst_w * sizeof(uint16_t));
        if (!x0_tbl || !x1_tbl || !fx_tbl) {
            free(x0_tbl);
            free(x1_tbl);
            free(fx_tbl);
            return;
        }
        heap_tbl = 1;
    }

    if (!cache_hit) {
        const double scale_x = (double)cw / (double)dst_w;
        const double min_sx = (double)cx;
        const double max_sx = (double)(cx + cw - 1);
        const int64_t max_xi = (int64_t)cx + (int64_t)cw - 1;
        for (int32_t dx = 0; dx < dst_w; dx++) {
            double sx = min_sx + ((double)dx + 0.5) * scale_x - 0.5;
            if (sx < min_sx) sx = min_sx;
            if (sx > max_sx) sx = max_sx;
            int64_t x0 = (int64_t)sx;
            int64_t x1 = (x0 < max_xi) ? (x0 + 1) : x0;
            x0_tbl[dx] = x0;
            x1_tbl[dx] = x1;
            fx_tbl[dx] = (uint16_t)((sx - (double)x0) * 256.0 + 0.5);
        }
    }

    XumResampleCtx rctx;
    rctx.src = src;
    rctx.dst = dst;
    rctx.src_stride = (size_t)src_stride;
    rctx.dst_stride = (size_t)dst_stride;
    rctx.dst_w = dst_w;
    rctx.max_yi = (int64_t)cy + (int64_t)ch - 1;
    rctx.scale_y = (double)ch / (double)dst_h;
    rctx.min_sy = (double)cy;
    rctx.max_sy = (double)(cy + ch - 1);
    rctx.x0_tbl = x0_tbl;
    rctx.x1_tbl = x1_tbl;
    rctx.fx_tbl = fx_tbl;

    if ((int64_t)dst_w * (int64_t)dst_h >= 65536) {
        xum_port_parallel_for(dst_h, 16, resample_plane_u8_rows, &rctx);
    } else {
        resample_plane_u8_rows(0, dst_h, &rctx);
    }

    if (heap_tbl) {
        free(x0_tbl);
        free(x1_tbl);
        free(fx_tbl);
    }
}

XUM_EXPORT int64_t xum_port_rgb24_resize(const uint8_t *src_rgb, int64_t src_w, int64_t src_h,
                                         uint8_t *dst_rgb, int64_t dst_w, int64_t dst_h) {
    if (!src_rgb || !dst_rgb || src_w <= 0 || src_h <= 0 || dst_w <= 0 || dst_h <= 0) {
        return -1;
    }
    return port_rgb24_resample_rect(src_rgb, src_w, src_h, 0, 0, src_w, src_h, dst_rgb, dst_w, dst_h);
}

XUM_EXPORT int64_t xum_port_rgb24_crop_scale(const uint8_t *src_rgb, int64_t src_w, int64_t src_h,
                                             int64_t cx, int64_t cy, int64_t cw, int64_t ch,
                                             uint8_t *dst_rgb, int64_t dst_w, int64_t dst_h) {
    if (!src_rgb || !dst_rgb || src_w <= 0 || src_h <= 0 ||
        dst_w <= 0 || dst_h <= 0 || cw <= 0 || ch <= 0) {
        return -1;
    }
    if (cx < 0) {
        cw += cx;
        cx = 0;
    }
    if (cy < 0) {
        ch += cy;
        cy = 0;
    }
    if (cx >= src_w) cx = src_w - 1;
    if (cy >= src_h) cy = src_h - 1;
    if (cw <= 0 || ch <= 0) return -1;
    if (cx + cw > src_w) cw = src_w - cx;
    if (cy + ch > src_h) ch = src_h - cy;
    if (cw <= 0 || ch <= 0) return -1;

    return port_rgb24_resample_rect(src_rgb, src_w, src_h, cx, cy, cw, ch, dst_rgb, dst_w, dst_h);
}

// ===================== Portable C11 Q14 BT.709 / BT.601 YUV <-> RGB24 =====================

// BT.709 limited-range (Y=16..235, Cb/Cr=16..240) exact Q14 coefficients:
//   Y  = 16  + (2991*R + 10064*G + 1016*B + 8192) >> 14
//   Cb = 128 + (-1649*R - 5547*G + 7196*B + 8192) >> 14
//   Cr = 128 + (7196*R - 6536*G - 660*B + 8192) >> 14
// Inverse (BT.709 limited-range):
//   yv = 19077 * (Y - 16)
//   R  = (yv + 29372*Cr + 8192) >> 14
//   G  = (yv - 3494*Cb - 8731*Cr + 8192) >> 14
//   B  = (yv + 34610*Cb + 8192) >> 14

typedef struct {
    const uint8_t *y_p;
    const uint8_t *u_p;
    const uint8_t *v_p;
    int64_t        y_stride;
    int64_t        u_stride;
    int64_t        v_stride;
    int64_t        w;
    int64_t        h;
    int            full_bt601;
    uint8_t       *rgb;
} XumYuvRgbCtx;

#if XUM_HAVE_NEON
static inline void neon_yuv_bt709_8px(uint8x8_t vy8, int16x8_t cb, int16x8_t cr,
                                      uint8x8_t *out_r, uint8x8_t *out_g, uint8x8_t *out_b) {
    const int16x8_t y16 = vreinterpretq_s16_u16(vsubl_u8(vy8, vdup_n_u8(16)));
    const int16x4_t y_l = vget_low_s16(y16);
    const int16x4_t y_h = vget_high_s16(y16);
    const int16x4_t cb_l = vget_low_s16(cb);
    const int16x4_t cb_h = vget_high_s16(cb);
    const int16x4_t cr_l = vget_low_s16(cr);
    const int16x4_t cr_h = vget_high_s16(cr);

    const int32x4_t c8192 = vdupq_n_s32(8192);
    const int16x4_t k19077 = vdup_n_s16(19077);
    const int32x4_t yv_l = vmlal_s16(c8192, y_l, k19077);
    const int32x4_t yv_h = vmlal_s16(c8192, y_h, k19077);

    const int16x4_t k29372 = vdup_n_s16(29372);
    const int32x4_t r_l = vmlal_s16(yv_l, cr_l, k29372);
    const int32x4_t r_h = vmlal_s16(yv_h, cr_h, k29372);

    const int16x4_t km3494 = vdup_n_s16(-3494);
    const int16x4_t km8731 = vdup_n_s16(-8731);
    int32x4_t g_l = vmlal_s16(yv_l, cb_l, km3494);
    g_l = vmlal_s16(g_l, cr_l, km8731);
    int32x4_t g_h = vmlal_s16(yv_h, cb_h, km3494);
    g_h = vmlal_s16(g_h, cr_h, km8731);

    const int16x4_t k17305 = vdup_n_s16(17305);
    const int32x4_t b_l = vmlal_s16(yv_l, vshl_n_s16(cb_l, 1), k17305);
    const int32x4_t b_h = vmlal_s16(yv_h, vshl_n_s16(cb_h, 1), k17305);

    *out_r = vqmovun_s16(vcombine_s16(vshrn_n_s32(r_l, 14), vshrn_n_s32(r_h, 14)));
    *out_g = vqmovun_s16(vcombine_s16(vshrn_n_s32(g_l, 14), vshrn_n_s32(g_h, 14)));
    *out_b = vqmovun_s16(vcombine_s16(vshrn_n_s32(b_l, 14), vshrn_n_s32(b_h, 14)));
}

static inline void neon_yuv_bt601full_8px(uint8x8_t vy8, int16x8_t cb, int16x8_t cr,
                                          uint8x8_t *out_r, uint8x8_t *out_g, uint8x8_t *out_b) {
    const int16x8_t y16 = vreinterpretq_s16_u16(vmovl_u8(vy8));
    const int16x4_t y_l = vget_low_s16(y16);
    const int16x4_t y_h = vget_high_s16(y16);
    const int16x4_t cb_l = vget_low_s16(cb);
    const int16x4_t cb_h = vget_high_s16(cb);
    const int16x4_t cr_l = vget_low_s16(cr);
    const int16x4_t cr_h = vget_high_s16(cr);

    const int32x4_t c8192 = vdupq_n_s32(8192);
    const int16x4_t k16384 = vdup_n_s16(16384);
    const int32x4_t yv_l = vmlal_s16(c8192, y_l, k16384);
    const int32x4_t yv_h = vmlal_s16(c8192, y_h, k16384);

    const int16x4_t k22970 = vdup_n_s16(22970);
    const int32x4_t r_l = vmlal_s16(yv_l, cr_l, k22970);
    const int32x4_t r_h = vmlal_s16(yv_h, cr_h, k22970);

    const int16x4_t km5638 = vdup_n_s16(-5638);
    const int16x4_t km11700 = vdup_n_s16(-11700);
    int32x4_t g_l = vmlal_s16(yv_l, cb_l, km5638);
    g_l = vmlal_s16(g_l, cr_l, km11700);
    int32x4_t g_h = vmlal_s16(yv_h, cb_h, km5638);
    g_h = vmlal_s16(g_h, cr_h, km11700);

    const int16x4_t k29032 = vdup_n_s16(29032);
    const int32x4_t b_l = vmlal_s16(yv_l, cb_l, k29032);
    const int32x4_t b_h = vmlal_s16(yv_h, cb_h, k29032);

    *out_r = vqmovun_s16(vcombine_s16(vshrn_n_s32(r_l, 14), vshrn_n_s32(r_h, 14)));
    *out_g = vqmovun_s16(vcombine_s16(vshrn_n_s32(g_l, 14), vshrn_n_s32(g_h, 14)));
    *out_b = vqmovun_s16(vcombine_s16(vshrn_n_s32(b_l, 14), vshrn_n_s32(b_h, 14)));
}

static inline uint8x16_t neon_rgb24_to_y_16px(uint8x16x3_t rgb) {
    const int32x4_t c8192 = vdupq_n_s32(8192);
    const int16x4_t k2991 = vdup_n_s16(2991);
    const int16x4_t k10064 = vdup_n_s16(10064);
    const int16x4_t k1016 = vdup_n_s16(1016);
    const int16x8_t c16 = vdupq_n_s16(16);
    const int16x8_t c235 = vdupq_n_s16(235);

    int16x8_t r_lo = vreinterpretq_s16_u16(vmovl_u8(vget_low_u8(rgb.val[0])));
    int16x8_t g_lo = vreinterpretq_s16_u16(vmovl_u8(vget_low_u8(rgb.val[1])));
    int16x8_t b_lo = vreinterpretq_s16_u16(vmovl_u8(vget_low_u8(rgb.val[2])));
    int16x8_t r_hi = vreinterpretq_s16_u16(vmovl_u8(vget_high_u8(rgb.val[0])));
    int16x8_t g_hi = vreinterpretq_s16_u16(vmovl_u8(vget_high_u8(rgb.val[1])));
    int16x8_t b_hi = vreinterpretq_s16_u16(vmovl_u8(vget_high_u8(rgb.val[2])));

    int32x4_t y0 = vmlal_s16(c8192, vget_low_s16(r_lo), k2991);
    y0 = vmlal_s16(y0, vget_low_s16(g_lo), k10064);
    y0 = vmlal_s16(y0, vget_low_s16(b_lo), k1016);

    int32x4_t y1 = vmlal_s16(c8192, vget_high_s16(r_lo), k2991);
    y1 = vmlal_s16(y1, vget_high_s16(g_lo), k10064);
    y1 = vmlal_s16(y1, vget_high_s16(b_lo), k1016);

    int32x4_t y2 = vmlal_s16(c8192, vget_low_s16(r_hi), k2991);
    y2 = vmlal_s16(y2, vget_low_s16(g_hi), k10064);
    y2 = vmlal_s16(y2, vget_low_s16(b_hi), k1016);

    int32x4_t y3 = vmlal_s16(c8192, vget_high_s16(r_hi), k2991);
    y3 = vmlal_s16(y3, vget_high_s16(g_hi), k10064);
    y3 = vmlal_s16(y3, vget_high_s16(b_hi), k1016);

    int16x8_t s_lo = vaddq_s16(vcombine_s16(vshrn_n_s32(y0, 14), vshrn_n_s32(y1, 14)), c16);
    int16x8_t s_hi = vaddq_s16(vcombine_s16(vshrn_n_s32(y2, 14), vshrn_n_s32(y3, 14)), c16);
    s_lo = vminq_s16(vmaxq_s16(s_lo, c16), c235);
    s_hi = vminq_s16(vmaxq_s16(s_hi, c16), c235);
    return vcombine_u8(vqmovun_s16(s_lo), vqmovun_s16(s_hi));
}

static inline void neon_rgb24_to_uv_8pairs(uint8x16x3_t rgb0, uint8x16x3_t rgb1,
                                           uint8x8_t *out_u, uint8x8_t *out_v) {
    int16x8_t rs = vreinterpretq_s16_u16(vaddq_u16(vpaddlq_u8(rgb0.val[0]), vpaddlq_u8(rgb1.val[0])));
    int16x8_t gs = vreinterpretq_s16_u16(vaddq_u16(vpaddlq_u8(rgb0.val[1]), vpaddlq_u8(rgb1.val[1])));
    int16x8_t bs = vreinterpretq_s16_u16(vaddq_u16(vpaddlq_u8(rgb0.val[2]), vpaddlq_u8(rgb1.val[2])));

    const int32x4_t c32768 = vdupq_n_s32(32768);
    const int16x8_t c128 = vdupq_n_s16(128);
    const int16x8_t c16 = vdupq_n_s16(16);
    const int16x8_t c240 = vdupq_n_s16(240);

    int32x4_t u_lo = vmlal_s16(c32768, vget_low_s16(rs), vdup_n_s16(-1649));
    u_lo = vmlal_s16(u_lo, vget_low_s16(gs), vdup_n_s16(-5547));
    u_lo = vmlal_s16(u_lo, vget_low_s16(bs), vdup_n_s16(7196));
    int32x4_t u_hi = vmlal_s16(c32768, vget_high_s16(rs), vdup_n_s16(-1649));
    u_hi = vmlal_s16(u_hi, vget_high_s16(gs), vdup_n_s16(-5547));
    u_hi = vmlal_s16(u_hi, vget_high_s16(bs), vdup_n_s16(7196));

    int32x4_t v_lo = vmlal_s16(c32768, vget_low_s16(rs), vdup_n_s16(7196));
    v_lo = vmlal_s16(v_lo, vget_low_s16(gs), vdup_n_s16(-6536));
    v_lo = vmlal_s16(v_lo, vget_low_s16(bs), vdup_n_s16(-660));
    int32x4_t v_hi = vmlal_s16(c32768, vget_high_s16(rs), vdup_n_s16(7196));
    v_hi = vmlal_s16(v_hi, vget_high_s16(gs), vdup_n_s16(-6536));
    v_hi = vmlal_s16(v_hi, vget_high_s16(bs), vdup_n_s16(-660));

    int16x8_t u16 = vaddq_s16(vcombine_s16(vshrn_n_s32(u_lo, 16), vshrn_n_s32(u_hi, 16)), c128);
    int16x8_t v16 = vaddq_s16(vcombine_s16(vshrn_n_s32(v_lo, 16), vshrn_n_s32(v_hi, 16)), c128);
    u16 = vminq_s16(vmaxq_s16(u16, c16), c240);
    v16 = vminq_s16(vmaxq_s16(v16, c16), c240);
    *out_u = vqmovun_s16(u16);
    *out_v = vqmovun_s16(v16);
}
#elif XUM_HAVE_SSE2
static inline void sse2_yuv_to_rgb24_8px(__m128i y16, __m128i cb, __m128i cr,
                                         int full_bt601, uint8_t *dst) {
    const __m128i zero = _mm_setzero_si128();
    const __m128i c_one = _mm_set1_epi16(1);
    if (!full_bt601) {
        y16 = _mm_sub_epi16(y16, _mm_set1_epi16(16));
    }

    const __m128i y_coeff = full_bt601
        ? _mm_set_epi16(8192, 16384, 8192, 16384, 8192, 16384, 8192, 16384)
        : _mm_set_epi16(8192, 19077, 8192, 19077, 8192, 19077, 8192, 19077);
    const __m128i y_base_lo = _mm_madd_epi16(_mm_unpacklo_epi16(y16, c_one), y_coeff);
    const __m128i y_base_hi = _mm_madd_epi16(_mm_unpackhi_epi16(y16, c_one), y_coeff);

    const __m128i cbcr_lo = _mm_unpacklo_epi16(cb, cr);
    const __m128i cbcr_hi = _mm_unpackhi_epi16(cb, cr);

    const __m128i r_coeff = full_bt601
        ? _mm_set_epi16(22970, 0, 22970, 0, 22970, 0, 22970, 0)
        : _mm_set_epi16(29372, 0, 29372, 0, 29372, 0, 29372, 0);
    const __m128i g_coeff = full_bt601
        ? _mm_set_epi16(-11700, -5638, -11700, -5638, -11700, -5638, -11700, -5638)
        : _mm_set_epi16(-8731, -3494, -8731, -3494, -8731, -3494, -8731, -3494);

    __m128i b_lo, b_hi;
    if (full_bt601) {
        const __m128i b_coeff = _mm_set_epi16(0, 29032, 0, 29032, 0, 29032, 0, 29032);
        b_lo = _mm_madd_epi16(cbcr_lo, b_coeff);
        b_hi = _mm_madd_epi16(cbcr_hi, b_coeff);
    } else {
        const __m128i cb2 = _mm_slli_epi16(cb, 1);
        const __m128i b_coeff = _mm_set_epi16(0, 17305, 0, 17305, 0, 17305, 0, 17305);
        b_lo = _mm_madd_epi16(_mm_unpacklo_epi16(cb2, cr), b_coeff);
        b_hi = _mm_madd_epi16(_mm_unpackhi_epi16(cb2, cr), b_coeff);
    }

    const __m128i r_lo = _mm_srai_epi32(_mm_add_epi32(y_base_lo, _mm_madd_epi16(cbcr_lo, r_coeff)), 14);
    const __m128i r_hi = _mm_srai_epi32(_mm_add_epi32(y_base_hi, _mm_madd_epi16(cbcr_hi, r_coeff)), 14);
    const __m128i g_lo = _mm_srai_epi32(_mm_add_epi32(y_base_lo, _mm_madd_epi16(cbcr_lo, g_coeff)), 14);
    const __m128i g_hi = _mm_srai_epi32(_mm_add_epi32(y_base_hi, _mm_madd_epi16(cbcr_hi, g_coeff)), 14);
    b_lo = _mm_srai_epi32(_mm_add_epi32(y_base_lo, b_lo), 14);
    b_hi = _mm_srai_epi32(_mm_add_epi32(y_base_hi, b_hi), 14);

    const __m128i r8 = _mm_packus_epi16(_mm_packs_epi32(r_lo, r_hi), zero);
    const __m128i g8 = _mm_packus_epi16(_mm_packs_epi32(g_lo, g_hi), zero);
    const __m128i b8 = _mm_packus_epi16(_mm_packs_epi32(b_lo, b_hi), zero);

    uint8_t rb[8], gb[8], bb[8];
    _mm_storel_epi64((__m128i *)(void *)rb, r8);
    _mm_storel_epi64((__m128i *)(void *)gb, g8);
    _mm_storel_epi64((__m128i *)(void *)bb, b8);
    for (int k = 0; k < 8; k++) {
        dst[k * 3 + 0] = rb[k];
        dst[k * 3 + 1] = gb[k];
        dst[k * 3 + 2] = bb[k];
    }
}

static inline __m128i sse2_rgb24_to_y_8px(const uint8_t *px) {
    const __m128i zero = _mm_setzero_si128();
    const __m128i c_one = _mm_set1_epi16(1);
    const __m128i vr = _mm_set_epi16(px[21], px[18], px[15], px[12], px[9], px[6], px[3], px[0]);
    const __m128i vg = _mm_set_epi16(px[22], px[19], px[16], px[13], px[10], px[7], px[4], px[1]);
    const __m128i vb = _mm_set_epi16(px[23], px[20], px[17], px[14], px[11], px[8], px[5], px[2]);

    const __m128i rg_coeff = _mm_set_epi16(10064, 2991, 10064, 2991, 10064, 2991, 10064, 2991);
    const __m128i b1_coeff = _mm_set_epi16(8192, 1016, 8192, 1016, 8192, 1016, 8192, 1016);

    const __m128i y_lo = _mm_srai_epi32(_mm_add_epi32(
        _mm_madd_epi16(_mm_unpacklo_epi16(vr, vg), rg_coeff),
        _mm_madd_epi16(_mm_unpacklo_epi16(vb, c_one), b1_coeff)), 14);
    const __m128i y_hi = _mm_srai_epi32(_mm_add_epi32(
        _mm_madd_epi16(_mm_unpackhi_epi16(vr, vg), rg_coeff),
        _mm_madd_epi16(_mm_unpackhi_epi16(vb, c_one), b1_coeff)), 14);

    const __m128i c16 = _mm_set1_epi16(16);
    const __m128i c235 = _mm_set1_epi16(235);
    __m128i y16 = _mm_add_epi16(_mm_packs_epi32(y_lo, y_hi), c16);
    y16 = _mm_min_epi16(_mm_max_epi16(y16, c16), c235);
    return _mm_packus_epi16(y16, zero);
}

static inline void sse2_rgb24_to_uv_4pairs(const uint8_t *p0, const uint8_t *p1,
                                           uint8_t *out_u4, uint8_t *out_v4) {
    const __m128i zero = _mm_setzero_si128();
    const __m128i c_one = _mm_set1_epi16(1);
    const __m128i r0 = _mm_set_epi16(p0[21], p0[18], p0[15], p0[12], p0[9], p0[6], p0[3], p0[0]);
    const __m128i g0 = _mm_set_epi16(p0[22], p0[19], p0[16], p0[13], p0[10], p0[7], p0[4], p0[1]);
    const __m128i b0 = _mm_set_epi16(p0[23], p0[20], p0[17], p0[14], p0[11], p0[8], p0[5], p0[2]);
    const __m128i r1 = _mm_set_epi16(p1[21], p1[18], p1[15], p1[12], p1[9], p1[6], p1[3], p1[0]);
    const __m128i g1 = _mm_set_epi16(p1[22], p1[19], p1[16], p1[13], p1[10], p1[7], p1[4], p1[1]);
    const __m128i b1 = _mm_set_epi16(p1[23], p1[20], p1[17], p1[14], p1[11], p1[8], p1[5], p1[2]);

    const __m128i rs = _mm_packs_epi32(_mm_madd_epi16(_mm_add_epi16(r0, r1), c_one), zero);
    const __m128i gs = _mm_packs_epi32(_mm_madd_epi16(_mm_add_epi16(g0, g1), c_one), zero);
    const __m128i bs = _mm_packs_epi32(_mm_madd_epi16(_mm_add_epi16(b0, b1), c_one), zero);

    const __m128i rg = _mm_unpacklo_epi16(rs, gs);
    const __m128i bz = _mm_unpacklo_epi16(bs, zero);
    const __m128i c32768 = _mm_set1_epi32(32768);

    const __m128i u_rg = _mm_set_epi16(-5547, -1649, -5547, -1649, -5547, -1649, -5547, -1649);
    const __m128i u_b  = _mm_set_epi16(0, 7196, 0, 7196, 0, 7196, 0, 7196);
    const __m128i u32 = _mm_srai_epi32(_mm_add_epi32(
        _mm_add_epi32(_mm_madd_epi16(rg, u_rg), _mm_madd_epi16(bz, u_b)), c32768), 16);

    const __m128i v_rg = _mm_set_epi16(-6536, 7196, -6536, 7196, -6536, 7196, -6536, 7196);
    const __m128i v_b  = _mm_set_epi16(0, -660, 0, -660, 0, -660, 0, -660);
    const __m128i v32 = _mm_srai_epi32(_mm_add_epi32(
        _mm_add_epi32(_mm_madd_epi16(rg, v_rg), _mm_madd_epi16(bz, v_b)), c32768), 16);

    const __m128i c128 = _mm_set1_epi16(128);
    const __m128i c16 = _mm_set1_epi16(16);
    const __m128i c240 = _mm_set1_epi16(240);
    __m128i u16 = _mm_add_epi16(_mm_packs_epi32(u32, zero), c128);
    __m128i v16 = _mm_add_epi16(_mm_packs_epi32(v32, zero), c128);
    u16 = _mm_min_epi16(_mm_max_epi16(u16, c16), c240);
    v16 = _mm_min_epi16(_mm_max_epi16(v16, c16), c240);

    uint32_t u4 = (uint32_t)_mm_cvtsi128_si32(_mm_packus_epi16(u16, zero));
    uint32_t v4 = (uint32_t)_mm_cvtsi128_si32(_mm_packus_epi16(v16, zero));
    memcpy(out_u4, &u4, 4);
    memcpy(out_v4, &v4, 4);
}
#endif

static void nv12_to_rgb24_rows(int64_t y_start, int64_t y_end, void *vctx) {
    const XumYuvRgbCtx *c = (const XumYuvRgbCtx *)vctx;
    const int64_t w = c->w;
    const int64_t w_even = w & ~1LL;

    for (int64_t y = y_start; y < y_end; y++) {
        const uint8_t *y_row = c->y_p + (size_t)y * (size_t)c->y_stride;
        const uint8_t *uv_row = c->u_p + (size_t)(y >> 1) * (size_t)c->u_stride;
        uint8_t *rgb_row = c->rgb + (size_t)y * (size_t)w * 3u;
        int64_t x = 0;

#if XUM_HAVE_NEON
        const uint8x8_t v128 = vdup_n_u8(128);
        for (; x + 16 <= w_even; x += 16) {
            const uint8x16_t vy = vld1q_u8(y_row + x);
            const uint8x8x2_t vuv = vld2_u8(uv_row + x);
            const uint8x8x2_t u_dup = vzip_u8(vuv.val[0], vuv.val[0]);
            const uint8x8x2_t v_dup = vzip_u8(vuv.val[1], vuv.val[1]);
            const int16x8_t cb_lo = vreinterpretq_s16_u16(vsubl_u8(u_dup.val[0], v128));
            const int16x8_t cb_hi = vreinterpretq_s16_u16(vsubl_u8(u_dup.val[1], v128));
            const int16x8_t cr_lo = vreinterpretq_s16_u16(vsubl_u8(v_dup.val[0], v128));
            const int16x8_t cr_hi = vreinterpretq_s16_u16(vsubl_u8(v_dup.val[1], v128));
            uint8x8_t r0, g0, b0, r1, g1, b1;
            neon_yuv_bt709_8px(vget_low_u8(vy), cb_lo, cr_lo, &r0, &g0, &b0);
            neon_yuv_bt709_8px(vget_high_u8(vy), cb_hi, cr_hi, &r1, &g1, &b1);
            uint8x16x3_t rgb;
            rgb.val[0] = vcombine_u8(r0, r1);
            rgb.val[1] = vcombine_u8(g0, g1);
            rgb.val[2] = vcombine_u8(b0, b1);
            vst3q_u8(rgb_row + (size_t)x * 3u, rgb);
        }
#elif XUM_HAVE_SSE2
        const __m128i zero = _mm_setzero_si128();
        const __m128i c128 = _mm_set1_epi16(128);
        for (; x + 8 <= w_even; x += 8) {
            const __m128i vy8 = _mm_loadl_epi64((const __m128i *)(const void *)(y_row + x));
            const __m128i vuv8 = _mm_loadl_epi64((const __m128i *)(const void *)(uv_row + x));
            const __m128i y16 = _mm_unpacklo_epi8(vy8, zero);
            const __m128i uv16 = _mm_unpacklo_epi8(vuv8, zero);
            const __m128i cb = _mm_sub_epi16(_mm_shufflehi_epi16(_mm_shufflelo_epi16(uv16, 0xA0), 0xA0), c128);
            const __m128i cr = _mm_sub_epi16(_mm_shufflehi_epi16(_mm_shufflelo_epi16(uv16, 0xF5), 0xF5), c128);
            sse2_yuv_to_rgb24_8px(y16, cb, cr, 0, rgb_row + (size_t)x * 3u);
        }
#endif

        for (; x < w_even; x += 2) {
            const int32_t cb = (int32_t)uv_row[x] - 128;
            const int32_t cr = (int32_t)uv_row[x + 1] - 128;
            const int32_t r_off = 29372 * cr + 8192;
            const int32_t g_off = -3494 * cb - 8731 * cr + 8192;
            const int32_t b_off = 34610 * cb + 8192;

            const int32_t y0 = 19077 * ((int32_t)y_row[x] - 16);
            const int32_t y1 = 19077 * ((int32_t)y_row[x + 1] - 16);

            uint8_t *out = rgb_row + (size_t)x * 3u;
            out[0] = clamp_u8_i32((y0 + r_off) >> 14);
            out[1] = clamp_u8_i32((y0 + g_off) >> 14);
            out[2] = clamp_u8_i32((y0 + b_off) >> 14);
            out[3] = clamp_u8_i32((y1 + r_off) >> 14);
            out[4] = clamp_u8_i32((y1 + g_off) >> 14);
            out[5] = clamp_u8_i32((y1 + b_off) >> 14);
        }
        if (w_even < w) {
            const int64_t xtail = w_even;
            const int32_t cb = (int32_t)uv_row[xtail] - 128;
            const int32_t cr = (int32_t)uv_row[xtail + 1] - 128;
            const int32_t yv = 19077 * ((int32_t)y_row[xtail] - 16);
            uint8_t *out = rgb_row + (size_t)xtail * 3u;
            out[0] = clamp_u8_i32((yv + 29372 * cr + 8192) >> 14);
            out[1] = clamp_u8_i32((yv - 3494 * cb - 8731 * cr + 8192) >> 14);
            out[2] = clamp_u8_i32((yv + 34610 * cb + 8192) >> 14);
        }
    }
}

XUM_EXPORT int64_t xum_port_nv12_to_rgb24(const uint8_t *src_y, int64_t y_stride,
                                          const uint8_t *src_uv, int64_t uv_stride,
                                          int64_t w, int64_t h, uint8_t *dst_rgb) {
    if (!src_y || !src_uv || !dst_rgb || w <= 0 || h <= 0) return -1;
    if (y_stride < w || uv_stride < ((w + 1) & ~1LL)) return -1;

    XumYuvRgbCtx ctx;
    ctx.y_p = src_y;
    ctx.u_p = src_uv;
    ctx.v_p = NULL;
    ctx.y_stride = y_stride;
    ctx.u_stride = uv_stride;
    ctx.v_stride = 0;
    ctx.w = w;
    ctx.h = h;
    ctx.full_bt601 = 0;
    ctx.rgb = dst_rgb;

    if (w * h >= 65536) {
        xum_port_parallel_for(h, 16, nv12_to_rgb24_rows, &ctx);
    } else {
        nv12_to_rgb24_rows(0, h, &ctx);
    }
    return 0;
}

static void rgb24_to_nv12_pairs(int64_t cy_start, int64_t cy_end, void *vctx) {
    const XumYuvRgbCtx *c = (const XumYuvRgbCtx *)vctx;
    const int64_t w = c->w;
    const size_t rgb_stride = (size_t)w * 3u;

    for (int64_t cy = cy_start; cy < cy_end; cy++) {
        const int64_t by = cy * 2;
        const uint8_t *rgb0 = c->rgb + (size_t)by * rgb_stride;
        const uint8_t *rgb1 = rgb0 + rgb_stride;
        uint8_t *y0 = (uint8_t *)c->y_p + (size_t)by * (size_t)c->y_stride;
        uint8_t *y1 = y0 + (size_t)c->y_stride;
        uint8_t *uv = (uint8_t *)c->u_p + (size_t)cy * (size_t)c->u_stride;
        int64_t bx = 0;

#if XUM_HAVE_NEON
        for (; bx + 16 <= w; bx += 16) {
            const uint8x16x3_t v0 = vld3q_u8(rgb0 + (size_t)bx * 3u);
            const uint8x16x3_t v1 = vld3q_u8(rgb1 + (size_t)bx * 3u);
            vst1q_u8(y0 + bx, neon_rgb24_to_y_16px(v0));
            vst1q_u8(y1 + bx, neon_rgb24_to_y_16px(v1));
            uint8x8x2_t uv_pair;
            neon_rgb24_to_uv_8pairs(v0, v1, &uv_pair.val[0], &uv_pair.val[1]);
            vst2_u8(uv + bx, uv_pair);
        }
#elif XUM_HAVE_SSE2
        for (; bx + 8 <= w; bx += 8) {
            const uint8_t *p0 = rgb0 + (size_t)bx * 3u;
            const uint8_t *p1 = rgb1 + (size_t)bx * 3u;
            _mm_storel_epi64((__m128i *)(void *)(y0 + bx), sse2_rgb24_to_y_8px(p0));
            _mm_storel_epi64((__m128i *)(void *)(y1 + bx), sse2_rgb24_to_y_8px(p1));
            uint8_t u4[4], v4[4];
            sse2_rgb24_to_uv_4pairs(p0, p1, u4, v4);
            for (int k = 0; k < 4; k++) {
                uv[bx + k * 2] = u4[k];
                uv[bx + k * 2 + 1] = v4[k];
            }
        }
#endif

        for (; bx < w; bx += 2) {
            const uint8_t *p00 = rgb0 + (size_t)bx * 3u;
            const uint8_t *p01 = p00 + 3;
            const uint8_t *p10 = rgb1 + (size_t)bx * 3u;
            const uint8_t *p11 = p10 + 3;

            const int32_t r00 = p00[0], g00 = p00[1], b00 = p00[2];
            const int32_t r01 = p01[0], g01 = p01[1], b01 = p01[2];
            const int32_t r10 = p10[0], g10 = p10[1], b10 = p10[2];
            const int32_t r11 = p11[0], g11 = p11[1], b11 = p11[2];

            y0[bx]     = clamp_range_i32(((2991 * r00 + 10064 * g00 + 1016 * b00 + 8192) >> 14) + 16, 16, 235);
            y0[bx + 1] = clamp_range_i32(((2991 * r01 + 10064 * g01 + 1016 * b01 + 8192) >> 14) + 16, 16, 235);
            y1[bx]     = clamp_range_i32(((2991 * r10 + 10064 * g10 + 1016 * b10 + 8192) >> 14) + 16, 16, 235);
            y1[bx + 1] = clamp_range_i32(((2991 * r11 + 10064 * g11 + 1016 * b11 + 8192) >> 14) + 16, 16, 235);

            const int32_t rs = r00 + r01 + r10 + r11;
            const int32_t gs = g00 + g01 + g10 + g11;
            const int32_t bs = b00 + b01 + b10 + b11;

            uv[bx]     = clamp_range_i32(((-1649 * rs - 5547 * gs + 7196 * bs + 32768) >> 16) + 128, 16, 240);
            uv[bx + 1] = clamp_range_i32((( 7196 * rs - 6536 * gs -  660 * bs + 32768) >> 16) + 128, 16, 240);
        }
    }
}

XUM_EXPORT int64_t xum_port_rgb24_to_nv12(const uint8_t *src_rgb, int64_t w, int64_t h,
                                          uint8_t *dst_y, int64_t y_stride,
                                          uint8_t *dst_uv, int64_t uv_stride) {
    if (!src_rgb || !dst_y || !dst_uv || w <= 0 || h <= 0) return -1;
    if ((w & 1) != 0 || (h & 1) != 0) return -1;
    if (y_stride < w || uv_stride < w) return -1;

    XumYuvRgbCtx ctx;
    ctx.y_p = dst_y;
    ctx.u_p = dst_uv;
    ctx.v_p = NULL;
    ctx.y_stride = y_stride;
    ctx.u_stride = uv_stride;
    ctx.v_stride = 0;
    ctx.w = w;
    ctx.h = h;
    ctx.full_bt601 = 0;
    ctx.rgb = (uint8_t *)(uintptr_t)src_rgb;

    if (w * h >= 65536) {
        xum_port_parallel_for(h >> 1, 8, rgb24_to_nv12_pairs, &ctx);
    } else {
        rgb24_to_nv12_pairs(0, h >> 1, &ctx);
    }
    return 0;
}

static void yuv420p_to_rgb24_rows(int64_t y_start, int64_t y_end, void *vctx) {
    const XumYuvRgbCtx *c = (const XumYuvRgbCtx *)vctx;
    const int64_t w = c->w;
    const int64_t w_even = w & ~1LL;

    for (int64_t y = y_start; y < y_end; y++) {
        const uint8_t *yr = c->y_p + (ptrdiff_t)y * (ptrdiff_t)c->y_stride;
        const uint8_t *ur = c->u_p + (ptrdiff_t)(y >> 1) * (ptrdiff_t)c->u_stride;
        const uint8_t *vr = c->v_p + (ptrdiff_t)(y >> 1) * (ptrdiff_t)c->v_stride;
        uint8_t *out = c->rgb + (size_t)y * (size_t)w * 3u;
        int64_t x = 0;

        if (c->full_bt601) {
#if XUM_HAVE_NEON
            const uint8x8_t v128 = vdup_n_u8(128);
            for (; x + 16 <= w_even; x += 16) {
                const uint8x16_t vy = vld1q_u8(yr + x);
                const uint8x8_t vu = vld1_u8(ur + (x >> 1));
                const uint8x8_t vv = vld1_u8(vr + (x >> 1));
                const uint8x8x2_t u_dup = vzip_u8(vu, vu);
                const uint8x8x2_t v_dup = vzip_u8(vv, vv);
                const int16x8_t cb_lo = vreinterpretq_s16_u16(vsubl_u8(u_dup.val[0], v128));
                const int16x8_t cb_hi = vreinterpretq_s16_u16(vsubl_u8(u_dup.val[1], v128));
                const int16x8_t cr_lo = vreinterpretq_s16_u16(vsubl_u8(v_dup.val[0], v128));
                const int16x8_t cr_hi = vreinterpretq_s16_u16(vsubl_u8(v_dup.val[1], v128));
                uint8x8_t r0, g0, b0, r1, g1, b1;
                neon_yuv_bt601full_8px(vget_low_u8(vy), cb_lo, cr_lo, &r0, &g0, &b0);
                neon_yuv_bt601full_8px(vget_high_u8(vy), cb_hi, cr_hi, &r1, &g1, &b1);
                uint8x16x3_t rgb;
                rgb.val[0] = vcombine_u8(r0, r1);
                rgb.val[1] = vcombine_u8(g0, g1);
                rgb.val[2] = vcombine_u8(b0, b1);
                vst3q_u8(out + (size_t)x * 3u, rgb);
            }
#elif XUM_HAVE_SSE2
            const __m128i zero = _mm_setzero_si128();
            const __m128i c128 = _mm_set1_epi16(128);
            for (; x + 8 <= w_even; x += 8) {
                uint32_t u4_raw = 0, v4_raw = 0;
                memcpy(&u4_raw, ur + (x >> 1), 4);
                memcpy(&v4_raw, vr + (x >> 1), 4);
                const __m128i vy8 = _mm_loadl_epi64((const __m128i *)(const void *)(yr + x));
                const __m128i vu4 = _mm_cvtsi32_si128((int)u4_raw);
                const __m128i vv4 = _mm_cvtsi32_si128((int)v4_raw);
                const __m128i vu8 = _mm_unpacklo_epi8(vu4, vu4);
                const __m128i vv8 = _mm_unpacklo_epi8(vv4, vv4);
                const __m128i y16 = _mm_unpacklo_epi8(vy8, zero);
                const __m128i cb = _mm_sub_epi16(_mm_unpacklo_epi8(vu8, zero), c128);
                const __m128i cr = _mm_sub_epi16(_mm_unpacklo_epi8(vv8, zero), c128);
                sse2_yuv_to_rgb24_8px(y16, cb, cr, 1, out + (size_t)x * 3u);
            }
#endif
            for (; x < w_even; x += 2) {
                const int64_t cx = x >> 1;
                const int32_t cb = (int32_t)ur[cx] - 128;
                const int32_t cr = (int32_t)vr[cx] - 128;
                const int32_t r_off = 22970 * cr + 8192;
                const int32_t g_off = -5638 * cb - 11700 * cr + 8192;
                const int32_t b_off = 29032 * cb + 8192;

                const int32_t y0 = 16384 * (int32_t)yr[x];
                const int32_t y1 = 16384 * (int32_t)yr[x + 1];

                uint8_t *dst = out + (size_t)x * 3u;
                dst[0] = clamp_u8_i32((y0 + r_off) >> 14);
                dst[1] = clamp_u8_i32((y0 + g_off) >> 14);
                dst[2] = clamp_u8_i32((y0 + b_off) >> 14);
                dst[3] = clamp_u8_i32((y1 + r_off) >> 14);
                dst[4] = clamp_u8_i32((y1 + g_off) >> 14);
                dst[5] = clamp_u8_i32((y1 + b_off) >> 14);
            }
            if (w_even < w) {
                const int64_t xtail = w_even;
                const int32_t cb = (int32_t)ur[xtail >> 1] - 128;
                const int32_t cr = (int32_t)vr[xtail >> 1] - 128;
                const int32_t yv = 16384 * (int32_t)yr[xtail];
                uint8_t *dst = out + (size_t)xtail * 3u;
                dst[0] = clamp_u8_i32((yv + 22970 * cr + 8192) >> 14);
                dst[1] = clamp_u8_i32((yv - 5638 * cb - 11700 * cr + 8192) >> 14);
                dst[2] = clamp_u8_i32((yv + 29032 * cb + 8192) >> 14);
            }
        } else {
#if XUM_HAVE_NEON
            const uint8x8_t v128 = vdup_n_u8(128);
            for (; x + 16 <= w_even; x += 16) {
                const uint8x16_t vy = vld1q_u8(yr + x);
                const uint8x8_t vu = vld1_u8(ur + (x >> 1));
                const uint8x8_t vv = vld1_u8(vr + (x >> 1));
                const uint8x8x2_t u_dup = vzip_u8(vu, vu);
                const uint8x8x2_t v_dup = vzip_u8(vv, vv);
                const int16x8_t cb_lo = vreinterpretq_s16_u16(vsubl_u8(u_dup.val[0], v128));
                const int16x8_t cb_hi = vreinterpretq_s16_u16(vsubl_u8(u_dup.val[1], v128));
                const int16x8_t cr_lo = vreinterpretq_s16_u16(vsubl_u8(v_dup.val[0], v128));
                const int16x8_t cr_hi = vreinterpretq_s16_u16(vsubl_u8(v_dup.val[1], v128));
                uint8x8_t r0, g0, b0, r1, g1, b1;
                neon_yuv_bt709_8px(vget_low_u8(vy), cb_lo, cr_lo, &r0, &g0, &b0);
                neon_yuv_bt709_8px(vget_high_u8(vy), cb_hi, cr_hi, &r1, &g1, &b1);
                uint8x16x3_t rgb;
                rgb.val[0] = vcombine_u8(r0, r1);
                rgb.val[1] = vcombine_u8(g0, g1);
                rgb.val[2] = vcombine_u8(b0, b1);
                vst3q_u8(out + (size_t)x * 3u, rgb);
            }
#elif XUM_HAVE_SSE2
            const __m128i zero = _mm_setzero_si128();
            const __m128i c128 = _mm_set1_epi16(128);
            for (; x + 8 <= w_even; x += 8) {
                uint32_t u4_raw = 0, v4_raw = 0;
                memcpy(&u4_raw, ur + (x >> 1), 4);
                memcpy(&v4_raw, vr + (x >> 1), 4);
                const __m128i vy8 = _mm_loadl_epi64((const __m128i *)(const void *)(yr + x));
                const __m128i vu4 = _mm_cvtsi32_si128((int)u4_raw);
                const __m128i vv4 = _mm_cvtsi32_si128((int)v4_raw);
                const __m128i vu8 = _mm_unpacklo_epi8(vu4, vu4);
                const __m128i vv8 = _mm_unpacklo_epi8(vv4, vv4);
                const __m128i y16 = _mm_unpacklo_epi8(vy8, zero);
                const __m128i cb = _mm_sub_epi16(_mm_unpacklo_epi8(vu8, zero), c128);
                const __m128i cr = _mm_sub_epi16(_mm_unpacklo_epi8(vv8, zero), c128);
                sse2_yuv_to_rgb24_8px(y16, cb, cr, 0, out + (size_t)x * 3u);
            }
#endif
            for (; x < w_even; x += 2) {
                const int64_t cx = x >> 1;
                const int32_t cb = (int32_t)ur[cx] - 128;
                const int32_t cr = (int32_t)vr[cx] - 128;
                const int32_t r_off = 29372 * cr + 8192;
                const int32_t g_off = -3494 * cb - 8731 * cr + 8192;
                const int32_t b_off = 34610 * cb + 8192;

                const int32_t y0 = 19077 * ((int32_t)yr[x] - 16);
                const int32_t y1 = 19077 * ((int32_t)yr[x + 1] - 16);

                uint8_t *dst = out + (size_t)x * 3u;
                dst[0] = clamp_u8_i32((y0 + r_off) >> 14);
                dst[1] = clamp_u8_i32((y0 + g_off) >> 14);
                dst[2] = clamp_u8_i32((y0 + b_off) >> 14);
                dst[3] = clamp_u8_i32((y1 + r_off) >> 14);
                dst[4] = clamp_u8_i32((y1 + g_off) >> 14);
                dst[5] = clamp_u8_i32((y1 + b_off) >> 14);
            }
            if (w_even < w) {
                const int64_t xtail = w_even;
                const int32_t cb = (int32_t)ur[xtail >> 1] - 128;
                const int32_t cr = (int32_t)vr[xtail >> 1] - 128;
                const int32_t yv = 19077 * ((int32_t)yr[xtail] - 16);
                uint8_t *dst = out + (size_t)xtail * 3u;
                dst[0] = clamp_u8_i32((yv + 29372 * cr + 8192) >> 14);
                dst[1] = clamp_u8_i32((yv - 3494 * cb - 8731 * cr + 8192) >> 14);
                dst[2] = clamp_u8_i32((yv + 34610 * cb + 8192) >> 14);
            }
        }
    }
}

void xum_port_yuv420p_to_rgb24_mt(const uint8_t *y_p, int32_t y_stride,
                                  const uint8_t *u_p, int32_t u_stride,
                                  const uint8_t *v_p, int32_t v_stride,
                                  int32_t w, int32_t h, int full_bt601, uint8_t *dst_rgb) {
    if (!y_p || !u_p || !v_p || !dst_rgb || w <= 0 || h <= 0) return;

    XumYuvRgbCtx ctx;
    ctx.y_p = y_p;
    ctx.u_p = u_p;
    ctx.v_p = v_p;
    ctx.y_stride = y_stride;
    ctx.u_stride = u_stride;
    ctx.v_stride = v_stride;
    ctx.w = w;
    ctx.h = h;
    ctx.full_bt601 = full_bt601;
    ctx.rgb = dst_rgb;

    if ((int64_t)w * (int64_t)h >= 65536) {
        xum_port_parallel_for(h, 16, yuv420p_to_rgb24_rows, &ctx);
    } else {
        yuv420p_to_rgb24_rows(0, h, &ctx);
    }
}

static void rgb24_to_yuv420p_y_rows(int64_t y_start, int64_t y_end, void *vctx) {
    const XumYuvRgbCtx *c = (const XumYuvRgbCtx *)vctx;
    const int64_t w = c->w;
    const size_t rgb_stride = (size_t)w * 3u;

    for (int64_t y = y_start; y < y_end; y++) {
        const uint8_t *rgb = c->rgb + (size_t)y * rgb_stride;
        uint8_t *yr = (uint8_t *)c->y_p + (ptrdiff_t)y * (ptrdiff_t)c->y_stride;
        int64_t x = 0;

#if XUM_HAVE_NEON
        for (; x + 16 <= w; x += 16) {
            const uint8x16x3_t v = vld3q_u8(rgb + (size_t)x * 3u);
            vst1q_u8(yr + x, neon_rgb24_to_y_16px(v));
        }
#elif XUM_HAVE_SSE2
        for (; x + 8 <= w; x += 8) {
            _mm_storel_epi64((__m128i *)(void *)(yr + x), sse2_rgb24_to_y_8px(rgb + (size_t)x * 3u));
        }
#endif

        for (; x < w; x++) {
            const uint8_t *px = rgb + (size_t)x * 3u;
            const int32_t r = px[0], g = px[1], b = px[2];
            yr[x] = clamp_range_i32(((2991 * r + 10064 * g + 1016 * b + 8192) >> 14) + 16, 16, 235);
        }
    }
}

static void rgb24_to_yuv420p_uv_rows(int64_t cy_start, int64_t cy_end, void *vctx) {
    const XumYuvRgbCtx *c = (const XumYuvRgbCtx *)vctx;
    const int64_t w = c->w;
    const int64_t h = c->h;
    const int64_t cw = (w + 1) >> 1;
    const int64_t cw_full = w >> 1;
    const size_t rgb_stride = (size_t)w * 3u;

    for (int64_t cy = cy_start; cy < cy_end; cy++) {
        const int64_t y0 = cy * 2;
        const int64_t y1 = (y0 + 1 < h) ? (y0 + 1) : y0;
        const uint8_t *row0 = c->rgb + (size_t)y0 * rgb_stride;
        const uint8_t *row1 = c->rgb + (size_t)y1 * rgb_stride;
        uint8_t *ur = (uint8_t *)c->u_p + (ptrdiff_t)cy * (ptrdiff_t)c->u_stride;
        uint8_t *vr = (uint8_t *)c->v_p + (ptrdiff_t)cy * (ptrdiff_t)c->v_stride;
        int64_t cx = 0;

#if XUM_HAVE_NEON
        for (; cx + 8 <= cw_full; cx += 8) {
            const uint8x16x3_t v0 = vld3q_u8(row0 + (size_t)cx * 6u);
            const uint8x16x3_t v1 = vld3q_u8(row1 + (size_t)cx * 6u);
            uint8x8_t u8, v8;
            neon_rgb24_to_uv_8pairs(v0, v1, &u8, &v8);
            vst1_u8(ur + cx, u8);
            vst1_u8(vr + cx, v8);
        }
#elif XUM_HAVE_SSE2
        for (; cx + 4 <= cw_full; cx += 4) {
            sse2_rgb24_to_uv_4pairs(row0 + (size_t)cx * 6u, row1 + (size_t)cx * 6u, ur + cx, vr + cx);
        }
#else
        (void)cw_full;
#endif

        for (; cx < cw; cx++) {
            const int64_t x0 = cx * 2;
            const int64_t x1 = (x0 + 1 < w) ? (x0 + 1) : x0;
            const uint8_t *p00 = row0 + (size_t)x0 * 3u;
            const uint8_t *p01 = row0 + (size_t)x1 * 3u;
            const uint8_t *p10 = row1 + (size_t)x0 * 3u;
            const uint8_t *p11 = row1 + (size_t)x1 * 3u;

            const int32_t rs = (int32_t)p00[0] + p01[0] + p10[0] + p11[0];
            const int32_t gs = (int32_t)p00[1] + p01[1] + p10[1] + p11[1];
            const int32_t bs = (int32_t)p00[2] + p01[2] + p10[2] + p11[2];

            ur[cx] = clamp_range_i32(((-1649 * rs - 5547 * gs + 7196 * bs + 32768) >> 16) + 128, 16, 240);
            vr[cx] = clamp_range_i32((( 7196 * rs - 6536 * gs -  660 * bs + 32768) >> 16) + 128, 16, 240);
        }
    }
}

void xum_port_rgb24_to_yuv420p_mt(const uint8_t *src_rgb, int32_t w, int32_t h,
                                  uint8_t *y_p, int32_t y_stride,
                                  uint8_t *u_p, int32_t u_stride,
                                  uint8_t *v_p, int32_t v_stride) {
    if (!src_rgb || !y_p || !u_p || !v_p || w <= 0 || h <= 0) return;

    XumYuvRgbCtx ctx;
    ctx.y_p = y_p;
    ctx.u_p = u_p;
    ctx.v_p = v_p;
    ctx.y_stride = y_stride;
    ctx.u_stride = u_stride;
    ctx.v_stride = v_stride;
    ctx.w = w;
    ctx.h = h;
    ctx.full_bt601 = 0;
    ctx.rgb = (uint8_t *)(uintptr_t)src_rgb;

    const int64_t ch = (int64_t)(h + 1) >> 1;
    if ((int64_t)w * (int64_t)h >= 65536) {
        xum_port_parallel_for(h, 16, rgb24_to_yuv420p_y_rows, &ctx);
        xum_port_parallel_for(ch, 8, rgb24_to_yuv420p_uv_rows, &ctx);
    } else {
        rgb24_to_yuv420p_y_rows(0, h, &ctx);
        rgb24_to_yuv420p_uv_rows(0, ch, &ctx);
    }
}

static void rgba32_to_yuv420p_y_rows(int64_t y_start, int64_t y_end, void *vctx) {
    const XumYuvRgbCtx *c = (const XumYuvRgbCtx *)vctx;
    const int64_t w = c->w;
    const size_t rgba_stride = (size_t)w * 4u;

    for (int64_t y = y_start; y < y_end; y++) {
        const uint8_t *rgba = c->rgb + (size_t)y * rgba_stride;
        uint8_t *yr = (uint8_t *)c->y_p + (ptrdiff_t)y * (ptrdiff_t)c->y_stride;
        int64_t x = 0;

#if XUM_HAVE_NEON
        for (; x + 16 <= w; x += 16) {
            const uint8x16x4_t v4 = vld4q_u8(rgba + (size_t)x * 4u);
            uint8x16x3_t v3;
            v3.val[0] = v4.val[0];
            v3.val[1] = v4.val[1];
            v3.val[2] = v4.val[2];
            vst1q_u8(yr + x, neon_rgb24_to_y_16px(v3));
        }
#endif
        for (; x < w; x++) {
            const uint8_t *px = rgba + (size_t)x * 4u;
            const int32_t r = px[0], g = px[1], b = px[2];
            yr[x] = clamp_range_i32(((2991 * r + 10064 * g + 1016 * b + 8192) >> 14) + 16, 16, 235);
        }
    }
}

static void rgba32_to_yuv420p_uv_rows(int64_t cy_start, int64_t cy_end, void *vctx) {
    const XumYuvRgbCtx *c = (const XumYuvRgbCtx *)vctx;
    const int64_t w = c->w;
    const int64_t h = c->h;
    const int64_t cw = (w + 1) >> 1;
    const int64_t cw_full = w >> 1;
    const size_t rgba_stride = (size_t)w * 4u;

    for (int64_t cy = cy_start; cy < cy_end; cy++) {
        const int64_t y0 = cy * 2;
        const int64_t y1 = (y0 + 1 < h) ? (y0 + 1) : y0;
        const uint8_t *row0 = c->rgb + (size_t)y0 * rgba_stride;
        const uint8_t *row1 = c->rgb + (size_t)y1 * rgba_stride;
        uint8_t *ur = (uint8_t *)c->u_p + (ptrdiff_t)cy * (ptrdiff_t)c->u_stride;
        uint8_t *vr = (uint8_t *)c->v_p + (ptrdiff_t)cy * (ptrdiff_t)c->v_stride;
        int64_t cx = 0;

#if XUM_HAVE_NEON
        for (; cx + 8 <= cw_full; cx += 8) {
            const uint8x16x4_t q0 = vld4q_u8(row0 + (size_t)cx * 8u);
            const uint8x16x4_t q1 = vld4q_u8(row1 + (size_t)cx * 8u);
            uint8x16x3_t v0, v1;
            v0.val[0] = q0.val[0]; v0.val[1] = q0.val[1]; v0.val[2] = q0.val[2];
            v1.val[0] = q1.val[0]; v1.val[1] = q1.val[1]; v1.val[2] = q1.val[2];
            uint8x8_t u8, v8;
            neon_rgb24_to_uv_8pairs(v0, v1, &u8, &v8);
            vst1_u8(ur + cx, u8);
            vst1_u8(vr + cx, v8);
        }
#else
        (void)cw_full;
#endif
        for (; cx < cw; cx++) {
            const int64_t x0 = cx * 2;
            const int64_t x1 = (x0 + 1 < w) ? (x0 + 1) : x0;
            const uint8_t *p00 = row0 + (size_t)x0 * 4u;
            const uint8_t *p01 = row0 + (size_t)x1 * 4u;
            const uint8_t *p10 = row1 + (size_t)x0 * 4u;
            const uint8_t *p11 = row1 + (size_t)x1 * 4u;

            const int32_t rs = (int32_t)p00[0] + p01[0] + p10[0] + p11[0];
            const int32_t gs = (int32_t)p00[1] + p01[1] + p10[1] + p11[1];
            const int32_t bs = (int32_t)p00[2] + p01[2] + p10[2] + p11[2];

            ur[cx] = clamp_range_i32(((-1649 * rs - 5547 * gs + 7196 * bs + 32768) >> 16) + 128, 16, 240);
            vr[cx] = clamp_range_i32((( 7196 * rs - 6536 * gs -  660 * bs + 32768) >> 16) + 128, 16, 240);
        }
    }
}

void xum_port_rgba32_to_yuv420p_mt(const uint8_t *src_rgba, int32_t w, int32_t h,
                                   uint8_t *y_p, int32_t y_stride,
                                   uint8_t *u_p, int32_t u_stride,
                                   uint8_t *v_p, int32_t v_stride) {
    if (!src_rgba || !y_p || !u_p || !v_p || w <= 0 || h <= 0) return;

    XumYuvRgbCtx ctx;
    ctx.y_p = y_p;
    ctx.u_p = u_p;
    ctx.v_p = v_p;
    ctx.y_stride = y_stride;
    ctx.u_stride = u_stride;
    ctx.v_stride = v_stride;
    ctx.w = w;
    ctx.h = h;
    ctx.full_bt601 = 0;
    ctx.rgb = (uint8_t *)(uintptr_t)src_rgba;

    const int64_t ch = (int64_t)(h + 1) >> 1;
    if ((int64_t)w * (int64_t)h >= 65536) {
        xum_port_parallel_for(h, 16, rgba32_to_yuv420p_y_rows, &ctx);
        xum_port_parallel_for(ch, 8, rgba32_to_yuv420p_uv_rows, &ctx);
    } else {
        rgba32_to_yuv420p_y_rows(0, h, &ctx);
        rgba32_to_yuv420p_uv_rows(0, ch, &ctx);
    }
}

// ===================== Portable C11 In-Place Grade/VFX + MAD =====================

static inline int64_t clamp_idx(int64_t v, int64_t hi) {
    if (v < 0) return 0;
    if (v > hi) return hi;
    return v;
}

#define XUM_TLS_FX_SCRATCH_MAX (64u * 1024u * 1024u)
typedef struct {
    uint8_t *buf;
    size_t   cap;
} XumTlsFxScratch;

#if XUM_OS_WINDOWS
static xum_once_t g_tls_fx_once = XUM_ONCE_INIT;
static DWORD g_tls_fx_fls = FLS_OUT_OF_INDEXES;
static void WINAPI xum_tls_fx_dtor(void *ptr) {
    XumTlsFxScratch *s = (XumTlsFxScratch *)ptr;
    if (s) {
        free(s->buf);
        free(s);
    }
}
static void xum_tls_fx_init(void) {
    g_tls_fx_fls = FlsAlloc(xum_tls_fx_dtor);
}
static XumTlsFxScratch *xum_get_tls_fx_state(void) {
    xum_call_once(&g_tls_fx_once, xum_tls_fx_init);
    if (g_tls_fx_fls == FLS_OUT_OF_INDEXES) return NULL;
    XumTlsFxScratch *s = (XumTlsFxScratch *)FlsGetValue(g_tls_fx_fls);
    if (!s) {
        s = (XumTlsFxScratch *)calloc(1, sizeof(XumTlsFxScratch));
        if (s) FlsSetValue(g_tls_fx_fls, s);
    }
    return s;
}
#else
static xum_once_t g_tls_fx_once = XUM_ONCE_INIT;
static pthread_key_t g_tls_fx_key;
static int g_tls_fx_key_ready = 0;
static void xum_tls_fx_dtor(void *ptr) {
    XumTlsFxScratch *s = (XumTlsFxScratch *)ptr;
    if (s) {
        free(s->buf);
        free(s);
    }
}
static void xum_tls_fx_init(void) {
    if (pthread_key_create(&g_tls_fx_key, xum_tls_fx_dtor) == 0) {
        g_tls_fx_key_ready = 1;
    }
}
static XumTlsFxScratch *xum_get_tls_fx_state(void) {
    xum_call_once(&g_tls_fx_once, xum_tls_fx_init);
    if (!g_tls_fx_key_ready) return NULL;
    XumTlsFxScratch *s = (XumTlsFxScratch *)pthread_getspecific(g_tls_fx_key);
    if (!s) {
        s = (XumTlsFxScratch *)calloc(1, sizeof(XumTlsFxScratch));
        if (s && pthread_setspecific(g_tls_fx_key, s) != 0) {
            free(s);
            return NULL;
        }
    }
    return s;
}
#endif

static uint8_t *xum_get_tls_fx_scratch(size_t need) {
    if (need == 0) need = 1;
    if (need > (size_t)XUM_TLS_FX_SCRATCH_MAX) {
        return (uint8_t *)malloc(need);
    }
    XumTlsFxScratch *s = xum_get_tls_fx_state();
    if (!s) {
        return (uint8_t *)malloc(need);
    }
    if (need > s->cap) {
        uint8_t *nb = (uint8_t *)realloc(s->buf, need);
        if (!nb) return NULL;
        s->buf = nb;
        s->cap = need;
    }
    return s->buf;
}

static void xum_release_fx_scratch(uint8_t *p) {
    XumTlsFxScratch *s = xum_get_tls_fx_state();
    if (p && (!s || p != s->buf)) {
        free(p);
    }
}

typedef struct {
    uint8_t       *rgb;
    uint8_t       *scratch;
    int64_t        w;
    int64_t        h;
    size_t         stride;
    size_t         scratch_stride;
    int64_t        rad;
    uint32_t       half_win;
    uint64_t       recip;
    float          sharpen;
} XumSpatialFxCtx;

static void blur_h_rows(int64_t y_start, int64_t y_end, void *vctx) {
    const XumSpatialFxCtx *c = (const XumSpatialFxCtx *)vctx;
    const int64_t w = c->w;
    const size_t stride = c->stride;
    const int64_t rad = c->rad;
    const uint32_t half_win = c->half_win;
    const uint64_t recip = c->recip;

    const int64_t left_end = (rad + 1 < w) ? (rad + 1) : w;
    const int64_t mid_end = w - rad;
    const int64_t right_start = (mid_end > left_end) ? mid_end : left_end;

    for (int64_t y = y_start; y < y_end; y++) {
        const uint8_t *srow = c->rgb + (size_t)y * stride;
        uint8_t *drow = c->scratch + (size_t)y * stride;
        int32_t sum[3] = {0, 0, 0};

        for (int64_t k = -rad; k <= rad; k++) {
            int64_t sx = clamp_idx(k, w - 1);
            const uint8_t *p = srow + (size_t)sx * 3u;
            sum[0] += p[0];
            sum[1] += p[1];
            sum[2] += p[2];
        }
        drow[0] = (uint8_t)(((uint64_t)(sum[0] + (int32_t)half_win) * recip) >> 32);
        drow[1] = (uint8_t)(((uint64_t)(sum[1] + (int32_t)half_win) * recip) >> 32);
        drow[2] = (uint8_t)(((uint64_t)(sum[2] + (int32_t)half_win) * recip) >> 32);

        for (int64_t x = 1; x < left_end; x++) {
            int64_t rem_x = clamp_idx(x - 1 - rad, w - 1);
            int64_t add_x = clamp_idx(x + rad, w - 1);
            const uint8_t *pr = srow + (size_t)rem_x * 3u;
            const uint8_t *pa = srow + (size_t)add_x * 3u;
            uint8_t *dst = drow + (size_t)x * 3u;
            for (int ch = 0; ch < 3; ch++) {
                sum[ch] += (int32_t)pa[ch] - (int32_t)pr[ch];
                dst[ch] = (uint8_t)(((uint64_t)(sum[ch] + (int32_t)half_win) * recip) >> 32);
            }
        }

        if (mid_end > left_end) {
            const uint8_t *pr = srow + (size_t)(left_end - 1 - rad) * 3u;
            const uint8_t *pa = srow + (size_t)(left_end + rad) * 3u;
            uint8_t *dst = drow + (size_t)left_end * 3u;
            for (int64_t x = left_end; x < mid_end; x++) {
                sum[0] += (int32_t)pa[0] - (int32_t)pr[0];
                sum[1] += (int32_t)pa[1] - (int32_t)pr[1];
                sum[2] += (int32_t)pa[2] - (int32_t)pr[2];
                dst[0] = (uint8_t)(((uint64_t)(sum[0] + (int32_t)half_win) * recip) >> 32);
                dst[1] = (uint8_t)(((uint64_t)(sum[1] + (int32_t)half_win) * recip) >> 32);
                dst[2] = (uint8_t)(((uint64_t)(sum[2] + (int32_t)half_win) * recip) >> 32);
                pr += 3;
                pa += 3;
                dst += 3;
            }
        }

        for (int64_t x = right_start; x < w; x++) {
            int64_t rem_x = clamp_idx(x - 1 - rad, w - 1);
            int64_t add_x = clamp_idx(x + rad, w - 1);
            const uint8_t *pr = srow + (size_t)rem_x * 3u;
            const uint8_t *pa = srow + (size_t)add_x * 3u;
            uint8_t *dst = drow + (size_t)x * 3u;
            for (int ch = 0; ch < 3; ch++) {
                sum[ch] += (int32_t)pa[ch] - (int32_t)pr[ch];
                dst[ch] = (uint8_t)(((uint64_t)(sum[ch] + (int32_t)half_win) * recip) >> 32);
            }
        }
    }
}

static void blur_v_stripes(int64_t y_start, int64_t y_end, void *vctx) {
    const XumSpatialFxCtx *c = (const XumSpatialFxCtx *)vctx;
    const int64_t h = c->h;
    const size_t stride = c->stride;
    const int64_t rad = c->rad;
    const uint32_t half_win = c->half_win;
    const uint64_t recip = c->recip;

    if (y_start >= y_end) return;

    int32_t stack_sum[12288];
    int32_t *col_sum = stack_sum;
    int heap_sum = 0;
    if (stride > 12288) {
        col_sum = (int32_t *)malloc(stride * sizeof(int32_t));
        if (!col_sum) return;
        heap_sum = 1;
    }
    memset(col_sum, 0, stride * sizeof(int32_t));

    for (int64_t k = y_start - rad; k <= y_start + rad; k++) {
        int64_t sy = clamp_idx(k, h - 1);
        const uint8_t *srow = c->scratch + (size_t)sy * stride;
        size_t i = 0;
#if XUM_HAVE_NEON
        for (; i + 8u <= stride; i += 8u) {
            uint16x8_t u16 = vmovl_u8(vld1_u8(srow + i));
            int32x4_t s0 = vld1q_s32(col_sum + i);
            int32x4_t s1 = vld1q_s32(col_sum + i + 4u);
            s0 = vaddq_s32(s0, vreinterpretq_s32_u32(vmovl_u16(vget_low_u16(u16))));
            s1 = vaddq_s32(s1, vreinterpretq_s32_u32(vmovl_u16(vget_high_u16(u16))));
            vst1q_s32(col_sum + i, s0);
            vst1q_s32(col_sum + i + 4u, s1);
        }
#endif
        for (; i < stride; i++) {
            col_sum[i] += (int32_t)srow[i];
        }
    }

    {
        uint8_t *drow = c->rgb + (size_t)y_start * stride;
        size_t i = 0;
#if XUM_HAVE_NEON
        if (recip <= 0xFFFFFFFFULL) {
            const int32x4_t vhw = vdupq_n_s32((int32_t)half_win);
            const uint32x2_t vrec = vdup_n_u32((uint32_t)recip);
            for (; i + 8u <= stride; i += 8u) {
                uint32x4_t s0 = vreinterpretq_u32_s32(vaddq_s32(vld1q_s32(col_sum + i), vhw));
                uint32x4_t s1 = vreinterpretq_u32_s32(vaddq_s32(vld1q_s32(col_sum + i + 4u), vhw));
                uint32x2_t d0 = vshrn_n_u64(vmull_u32(vget_low_u32(s0), vrec), 32);
                uint32x2_t d1 = vshrn_n_u64(vmull_u32(vget_high_u32(s0), vrec), 32);
                uint32x2_t d2 = vshrn_n_u64(vmull_u32(vget_low_u32(s1), vrec), 32);
                uint32x2_t d3 = vshrn_n_u64(vmull_u32(vget_high_u32(s1), vrec), 32);
                uint16x4_t q0 = vmovn_u32(vcombine_u32(d0, d1));
                uint16x4_t q1 = vmovn_u32(vcombine_u32(d2, d3));
                vst1_u8(drow + i, vmovn_u16(vcombine_u16(q0, q1)));
            }
        }
#endif
        for (; i < stride; i++) {
            drow[i] = (uint8_t)(((uint64_t)(col_sum[i] + (int32_t)half_win) * recip) >> 32);
        }
    }

    for (int64_t y = y_start + 1; y < y_end; y++) {
        int64_t rem_y = clamp_idx(y - 1 - rad, h - 1);
        int64_t add_y = clamp_idx(y + rad, h - 1);
        const uint8_t *r_rem = c->scratch + (size_t)rem_y * stride;
        const uint8_t *r_add = c->scratch + (size_t)add_y * stride;
        uint8_t *drow = c->rgb + (size_t)y * stride;
        size_t i = 0;
#if XUM_HAVE_NEON
        if (recip <= 0xFFFFFFFFULL) {
            const int32x4_t vhw = vdupq_n_s32((int32_t)half_win);
            const uint32x2_t vrec = vdup_n_u32((uint32_t)recip);
            for (; i + 8u <= stride; i += 8u) {
                int16x8_t diff16 = vreinterpretq_s16_u16(vsubl_u8(vld1_u8(r_add + i), vld1_u8(r_rem + i)));
                int32x4_t c0 = vaddw_s16(vld1q_s32(col_sum + i), vget_low_s16(diff16));
                int32x4_t c1 = vaddw_s16(vld1q_s32(col_sum + i + 4u), vget_high_s16(diff16));
                vst1q_s32(col_sum + i, c0);
                vst1q_s32(col_sum + i + 4u, c1);
                uint32x4_t u0 = vreinterpretq_u32_s32(vaddq_s32(c0, vhw));
                uint32x4_t u1 = vreinterpretq_u32_s32(vaddq_s32(c1, vhw));
                uint32x2_t d0 = vshrn_n_u64(vmull_u32(vget_low_u32(u0), vrec), 32);
                uint32x2_t d1 = vshrn_n_u64(vmull_u32(vget_high_u32(u0), vrec), 32);
                uint32x2_t d2 = vshrn_n_u64(vmull_u32(vget_low_u32(u1), vrec), 32);
                uint32x2_t d3 = vshrn_n_u64(vmull_u32(vget_high_u32(u1), vrec), 32);
                uint16x4_t q0 = vmovn_u32(vcombine_u32(d0, d1));
                uint16x4_t q1 = vmovn_u32(vcombine_u32(d2, d3));
                vst1_u8(drow + i, vmovn_u16(vcombine_u16(q0, q1)));
            }
        }
#endif
        for (; i < stride; i++) {
            int32_t s = col_sum[i] + (int32_t)r_add[i] - (int32_t)r_rem[i];
            col_sum[i] = s;
            drow[i] = (uint8_t)(((uint64_t)(s + (int32_t)half_win) * recip) >> 32);
        }
    }

    if (heap_sum) free(col_sum);
}

static inline void sharpen_u8_interior(const uint8_t *r0, const uint8_t *r1, const uint8_t *r2,
                                       uint8_t *drow, size_t start_i, size_t end_i, size_t step,
                                       float sharpen, int32_t k_q10) {
    size_t i = start_i;
    if (k_q10 >= 0 && k_q10 <= 16000) {
#if XUM_HAVE_NEON
        const int16x4_t k16 = vdup_n_s16((int16_t)k_q10);
        const int32x4_t c512 = vdupq_n_s32(512);
        for (; i + 16u <= end_i; i += 16u) {
            const uint8x16_t a0 = vld1q_u8(r0 + i - step);
            const uint8x16_t a1 = vld1q_u8(r0 + i);
            const uint8x16_t a2 = vld1q_u8(r0 + i + step);
            const uint8x16_t b0 = vld1q_u8(r1 + i - step);
            const uint8x16_t b1 = vld1q_u8(r1 + i);
            const uint8x16_t b2 = vld1q_u8(r1 + i + step);
            const uint8x16_t c0 = vld1q_u8(r2 + i - step);
            const uint8x16_t c1 = vld1q_u8(r2 + i);
            const uint8x16_t c2 = vld1q_u8(r2 + i + step);

            uint16x8_t sum_lo = vaddl_u8(vget_low_u8(a0), vget_low_u8(a1));
            sum_lo = vaddw_u8(sum_lo, vget_low_u8(a2));
            sum_lo = vaddw_u8(sum_lo, vget_low_u8(b0));
            sum_lo = vaddw_u8(sum_lo, vget_low_u8(b1));
            sum_lo = vaddw_u8(sum_lo, vget_low_u8(b2));
            sum_lo = vaddw_u8(sum_lo, vget_low_u8(c0));
            sum_lo = vaddw_u8(sum_lo, vget_low_u8(c1));
            sum_lo = vaddw_u8(sum_lo, vget_low_u8(c2));

            uint16x8_t sum_hi = vaddl_u8(vget_high_u8(a0), vget_high_u8(a1));
            sum_hi = vaddw_u8(sum_hi, vget_high_u8(a2));
            sum_hi = vaddw_u8(sum_hi, vget_high_u8(b0));
            sum_hi = vaddw_u8(sum_hi, vget_high_u8(b1));
            sum_hi = vaddw_u8(sum_hi, vget_high_u8(b2));
            sum_hi = vaddw_u8(sum_hi, vget_high_u8(c0));
            sum_hi = vaddw_u8(sum_hi, vget_high_u8(c1));
            sum_hi = vaddw_u8(sum_hi, vget_high_u8(c2));

            const uint16x8_t cen_lo = vmovl_u8(vget_low_u8(b1));
            const uint16x8_t cen_hi = vmovl_u8(vget_high_u8(b1));
            const int16x8_t cen9_lo = vreinterpretq_s16_u16(vaddq_u16(vshlq_n_u16(cen_lo, 3), cen_lo));
            const int16x8_t cen9_hi = vreinterpretq_s16_u16(vaddq_u16(vshlq_n_u16(cen_hi, 3), cen_hi));
            const int16x8_t diff_lo = vsubq_s16(cen9_lo, vreinterpretq_s16_u16(sum_lo));
            const int16x8_t diff_hi = vsubq_s16(cen9_hi, vreinterpretq_s16_u16(sum_hi));

            const int32x4_t d0 = vmlal_s16(c512, vget_low_s16(diff_lo), k16);
            const int32x4_t d1 = vmlal_s16(c512, vget_high_s16(diff_lo), k16);
            const int32x4_t d2 = vmlal_s16(c512, vget_low_s16(diff_hi), k16);
            const int32x4_t d3 = vmlal_s16(c512, vget_high_s16(diff_hi), k16);

            const int16x8_t out_lo = vaddq_s16(vreinterpretq_s16_u16(cen_lo),
                                               vcombine_s16(vshrn_n_s32(d0, 10), vshrn_n_s32(d1, 10)));
            const int16x8_t out_hi = vaddq_s16(vreinterpretq_s16_u16(cen_hi),
                                               vcombine_s16(vshrn_n_s32(d2, 10), vshrn_n_s32(d3, 10)));
            vst1q_u8(drow + i, vcombine_u8(vqmovun_s16(out_lo), vqmovun_s16(out_hi)));
        }
#elif XUM_HAVE_SSE2
        const __m128i zero = _mm_setzero_si128();
        const __m128i c_one = _mm_set1_epi16(1);
        const __m128i k_coeff = _mm_set_epi16(512, (int16_t)k_q10, 512, (int16_t)k_q10,
                                              512, (int16_t)k_q10, 512, (int16_t)k_q10);
        for (; i + 8u <= end_i; i += 8u) {
            const __m128i a0 = _mm_unpacklo_epi8(_mm_loadl_epi64((const __m128i *)(const void *)(r0 + i - step)), zero);
            const __m128i a1 = _mm_unpacklo_epi8(_mm_loadl_epi64((const __m128i *)(const void *)(r0 + i)), zero);
            const __m128i a2 = _mm_unpacklo_epi8(_mm_loadl_epi64((const __m128i *)(const void *)(r0 + i + step)), zero);
            const __m128i b0 = _mm_unpacklo_epi8(_mm_loadl_epi64((const __m128i *)(const void *)(r1 + i - step)), zero);
            const __m128i b1 = _mm_unpacklo_epi8(_mm_loadl_epi64((const __m128i *)(const void *)(r1 + i)), zero);
            const __m128i b2 = _mm_unpacklo_epi8(_mm_loadl_epi64((const __m128i *)(const void *)(r1 + i + step)), zero);
            const __m128i c0 = _mm_unpacklo_epi8(_mm_loadl_epi64((const __m128i *)(const void *)(r2 + i - step)), zero);
            const __m128i c1 = _mm_unpacklo_epi8(_mm_loadl_epi64((const __m128i *)(const void *)(r2 + i)), zero);
            const __m128i c2 = _mm_unpacklo_epi8(_mm_loadl_epi64((const __m128i *)(const void *)(r2 + i + step)), zero);

            __m128i sum9 = _mm_add_epi16(_mm_add_epi16(a0, a1), a2);
            sum9 = _mm_add_epi16(sum9, _mm_add_epi16(_mm_add_epi16(b0, b1), b2));
            sum9 = _mm_add_epi16(sum9, _mm_add_epi16(_mm_add_epi16(c0, c1), c2));
            const __m128i cen9 = _mm_add_epi16(_mm_slli_epi16(b1, 3), b1);
            const __m128i diff = _mm_sub_epi16(cen9, sum9);

            const __m128i d_lo = _mm_srai_epi32(_mm_madd_epi16(_mm_unpacklo_epi16(diff, c_one), k_coeff), 10);
            const __m128i d_hi = _mm_srai_epi32(_mm_madd_epi16(_mm_unpackhi_epi16(diff, c_one), k_coeff), 10);
            const __m128i out16 = _mm_add_epi16(b1, _mm_packs_epi32(d_lo, d_hi));
            _mm_storel_epi64((__m128i *)(void *)(drow + i), _mm_packus_epi16(out16, zero));
        }
#endif
        for (; i < end_i; i++) {
            const int32_t sum9 =
                (int32_t)r0[i - step] + (int32_t)r0[i] + (int32_t)r0[i + step] +
                (int32_t)r1[i - step] + (int32_t)r1[i] + (int32_t)r1[i + step] +
                (int32_t)r2[i - step] + (int32_t)r2[i] + (int32_t)r2[i + step];
            const int32_t center = (int32_t)r1[i];
            const int32_t diff = 9 * center - sum9;
            drow[i] = clamp_u8_i32(center + ((diff * k_q10 + 512) >> 10));
        }
        return;
    }

    const float inv9 = 1.0f / 9.0f;
    for (; i < end_i; i++) {
        const float sum9 = (float)(
            (int32_t)r0[i - step] + (int32_t)r0[i] + (int32_t)r0[i + step] +
            (int32_t)r1[i - step] + (int32_t)r1[i] + (int32_t)r1[i + step] +
            (int32_t)r2[i - step] + (int32_t)r2[i] + (int32_t)r2[i + step]);
        const float center = (float)r1[i];
        drow[i] = clamp_u8_f32(center + sharpen * (center - sum9 * inv9));
    }
}

static void sharpen_rows(int64_t y_start, int64_t y_end, void *vctx) {
    const XumSpatialFxCtx *c = (const XumSpatialFxCtx *)vctx;
    const int64_t w = c->w;
    const int64_t h = c->h;
    const size_t stride = c->stride;
    const float sharpen = c->sharpen;
    const float inv9 = 1.0f / 9.0f;
    const int32_t k_q10 = (int32_t)lrintf(sharpen * 1024.0f / 9.0f);

    for (int64_t y = y_start; y < y_end; y++) {
        int64_t ym = (y > 0) ? (y - 1) : 0;
        int64_t yp = (y + 1 < h) ? (y + 1) : (h - 1);
        const uint8_t *r0 = c->scratch + (size_t)ym * stride;
        const uint8_t *r1 = c->scratch + (size_t)y * stride;
        const uint8_t *r2 = c->scratch + (size_t)yp * stride;
        uint8_t *drow = c->rgb + (size_t)y * stride;

        // Left border pixel (x = 0)
        {
            const size_t op = (w > 1) ? 3u : 0u;
            for (size_t ch = 0; ch < 3; ch++) {
                float sum9 = (float)(
                    (int32_t)r0[ch] + (int32_t)r0[ch] + (int32_t)r0[op + ch] +
                    (int32_t)r1[ch] + (int32_t)r1[ch] + (int32_t)r1[op + ch] +
                    (int32_t)r2[ch] + (int32_t)r2[ch] + (int32_t)r2[op + ch]);
                float center = (float)r1[ch];
                drow[ch] = clamp_u8_f32(center + sharpen * (center - sum9 * inv9));
            }
        }

        // Branch-free interior bytes (NEON / SSE2 vectorized)
        if (w > 2) {
            sharpen_u8_interior(r0, r1, r2, drow, 3u, stride - 3u, 3u, sharpen, k_q10);
        }

        // Right border pixel (x = w - 1)
        if (w > 1) {
            const size_t oc = stride - 3u;
            const size_t om = oc - 3u;
            for (size_t ch = 0; ch < 3; ch++) {
                float sum9 = (float)(
                    (int32_t)r0[om + ch] + (int32_t)r0[oc + ch] + (int32_t)r0[oc + ch] +
                    (int32_t)r1[om + ch] + (int32_t)r1[oc + ch] + (int32_t)r1[oc + ch] +
                    (int32_t)r2[om + ch] + (int32_t)r2[oc + ch] + (int32_t)r2[oc + ch]);
                float center = (float)r1[oc + ch];
                drow[oc + ch] = clamp_u8_f32(center + sharpen * (center - sum9 * inv9));
            }
        }
    }
}

static void sharpen_y8_rows(int64_t y_start, int64_t y_end, void *vctx) {
    const XumSpatialFxCtx *c = (const XumSpatialFxCtx *)vctx;
    const int64_t w = c->w;
    const int64_t h = c->h;
    const size_t dst_stride = c->stride;
    const size_t src_stride = c->scratch_stride;
    const float sharpen = c->sharpen;
    const float inv9 = 1.0f / 9.0f;
    const int32_t k_q10 = (int32_t)lrintf(sharpen * 1024.0f / 9.0f);

    for (int64_t y = y_start; y < y_end; y++) {
        int64_t ym = (y > 0) ? (y - 1) : 0;
        int64_t yp = (y + 1 < h) ? (y + 1) : (h - 1);
        const uint8_t *r0 = c->scratch + (size_t)ym * src_stride;
        const uint8_t *r1 = c->scratch + (size_t)y * src_stride;
        const uint8_t *r2 = c->scratch + (size_t)yp * src_stride;
        uint8_t *drow = c->rgb + (size_t)y * dst_stride;

        // Left border pixel (x = 0)
        {
            const size_t op = (w > 1) ? 1u : 0u;
            float sum9 = (float)(
                (int32_t)r0[0] + (int32_t)r0[0] + (int32_t)r0[op] +
                (int32_t)r1[0] + (int32_t)r1[0] + (int32_t)r1[op] +
                (int32_t)r2[0] + (int32_t)r2[0] + (int32_t)r2[op]);
            float center = (float)r1[0];
            drow[0] = clamp_u8_f32(center + sharpen * (center - sum9 * inv9));
        }

        if (w > 2) {
            sharpen_u8_interior(r0, r1, r2, drow, 1u, (size_t)w - 1u, 1u, sharpen, k_q10);
        }

        // Right border pixel (x = w - 1)
        if (w > 1) {
            const size_t oc = (size_t)w - 1u;
            const size_t om = oc - 1u;
            float sum9 = (float)(
                (int32_t)r0[om] + (int32_t)r0[oc] + (int32_t)r0[oc] +
                (int32_t)r1[om] + (int32_t)r1[oc] + (int32_t)r1[oc] +
                (int32_t)r2[om] + (int32_t)r2[oc] + (int32_t)r2[oc]);
            float center = (float)r1[oc];
            drow[oc] = clamp_u8_f32(center + sharpen * (center - sum9 * inv9));
        }
    }
}

typedef struct {
    uint8_t        *rgb;
    uint8_t        *u_p;
    uint8_t        *v_p;
    int64_t         w;
    int64_t         h;
    size_t          stride;
    size_t          u_stride;
    size_t          v_stride;
    const uint8_t  *lut256;
    const float    *in_lut;
    const float    *gamma_lut;
    const float    *vig_x2;
    const uint16_t *vig_q12;
    const uint8_t  *post_lut;
    float           saturation;
    float           sep_amt;
    float           vignette;
    float           inv_h;
    float           vig_half_h;
    float           vig_dy_scale;
    int32_t         uv_lo;
    int32_t         uv_hi;
    int             do_sat;
    int             do_gam;
    int             do_sep;
    int             do_vig;
    int             do_post_lut;
} XumColorFxCtx;

static void init_cos4_vig(float vignette, int64_t w, int64_t h,
                          uint16_t vig_q12[4096], float *vig_x2,
                          float *out_half_h, float *out_dy_scale) {
    static _Thread_local int tls_vig_valid = 0;
    static _Thread_local float tls_vig_val = -1.0f;
    static _Thread_local uint16_t tls_vig_q12[4096];

    const float half_w = 0.5f * (float)w;
    const float half_h = 0.5f * (float)h;
    float dmax2 = half_w * half_w + half_h * half_h;
    if (dmax2 < 1.0f) dmax2 = 1.0f;
    const float scale_t = 4095.0f / dmax2;

    if (!tls_vig_valid || tls_vig_val != vignette) {
        const float angle = 0.7853981633974483f * vignette;
        for (int k = 0; k < 4096; k++) {
            float t = (float)k * (1.0f / 4095.0f);
            float ang = angle * sqrtf(t);
            if (ang > 1.5707963f) ang = 1.5707963f;
            float c = cosf(ang);
            float v = c * c;
            v = v * v;
            int32_t q = (int32_t)(v * 4096.0f + 0.5f);
            if (q < 0) q = 0;
            if (q > 4096) q = 4096;
            tls_vig_q12[k] = (uint16_t)q;
        }
        tls_vig_val = vignette;
        tls_vig_valid = 1;
    }
    memcpy(vig_q12, tls_vig_q12, sizeof(tls_vig_q12));

    for (int64_t x = 0; x < w; x++) {
        float dx = ((float)x + 0.5f) - half_w;
        vig_x2[x] = dx * dx * scale_t;
    }
    *out_half_h = half_h;
    *out_dy_scale = scale_t;
}

static void grade_lut_rows(int64_t y_start, int64_t y_end, void *vctx) {
    const XumColorFxCtx *c = (const XumColorFxCtx *)vctx;
    const uint8_t *lut = c->lut256;
    const size_t stride = c->stride;

    for (int64_t y = y_start; y < y_end; y++) {
        uint8_t *row = c->rgb + (size_t)y * stride;
        for (size_t i = 0; i < stride; i++) {
            row[i] = lut[row[i]];
        }
    }
}

static void grade_lut_vig_rows(int64_t y_start, int64_t y_end, void *vctx) {
    const XumColorFxCtx *c = (const XumColorFxCtx *)vctx;
    const int64_t w = c->w;
    const size_t stride = c->stride;
    const uint8_t *base_lut = c->lut256;
    const uint8_t *post_lut = c->post_lut;
    const float *vig_x2 = c->vig_x2;
    const uint16_t *vig_q12 = c->vig_q12;
    const float half_h = c->vig_half_h;
    const float dy_scale = c->vig_dy_scale;
    const int do_post_lut = c->do_post_lut;

    for (int64_t y = y_start; y < y_end; y++) {
        const float dy = ((float)y + 0.5f) - half_h;
        const float dy2s = dy * dy * dy_scale + 0.5f;
        uint8_t *row = c->rgb + (size_t)y * stride;

        if (do_post_lut) {
            for (int64_t x = 0; x < w; x++) {
                int vi = (int)(vig_x2[x] + dy2s);
                if (vi > 4095) vi = 4095;
                const uint32_t vf_q12 = vig_q12[vi];
                uint8_t *px = row + (size_t)x * 3u;
                px[0] = post_lut[(uint8_t)(((uint32_t)base_lut[px[0]] * vf_q12 + 2048u) >> 12)];
                px[1] = post_lut[(uint8_t)(((uint32_t)base_lut[px[1]] * vf_q12 + 2048u) >> 12)];
                px[2] = post_lut[(uint8_t)(((uint32_t)base_lut[px[2]] * vf_q12 + 2048u) >> 12)];
            }
        } else {
            for (int64_t x = 0; x < w; x++) {
                int vi = (int)(vig_x2[x] + dy2s);
                if (vi > 4095) vi = 4095;
                const uint32_t vf_q12 = vig_q12[vi];
                uint8_t *px = row + (size_t)x * 3u;
                px[0] = (uint8_t)(((uint32_t)base_lut[px[0]] * vf_q12 + 2048u) >> 12);
                px[1] = (uint8_t)(((uint32_t)base_lut[px[1]] * vf_q12 + 2048u) >> 12);
                px[2] = (uint8_t)(((uint32_t)base_lut[px[2]] * vf_q12 + 2048u) >> 12);
            }
        }
    }
}

static void y8_lut_rows(int64_t y_start, int64_t y_end, void *vctx) {
    const XumColorFxCtx *c = (const XumColorFxCtx *)vctx;
    const uint8_t *lut = c->lut256;
    const int64_t w = c->w;
    const size_t stride = c->stride;

    for (int64_t y = y_start; y < y_end; y++) {
        uint8_t *row = c->rgb + (size_t)y * stride;
        for (int64_t x = 0; x < w; x++) {
            row[x] = lut[row[x]];
        }
    }
}

static void y8_lut_vig_rows(int64_t y_start, int64_t y_end, void *vctx) {
    const XumColorFxCtx *c = (const XumColorFxCtx *)vctx;
    const int64_t w = c->w;
    const size_t stride = c->stride;
    const uint8_t *base_lut = c->lut256;
    const uint8_t *out_lut = c->post_lut;
    const float *vig_x2 = c->vig_x2;
    const uint16_t *vig_q12 = c->vig_q12;
    const float half_h = c->vig_half_h;
    const float dy_scale = c->vig_dy_scale;

    for (int64_t y = y_start; y < y_end; y++) {
        const float dy = ((float)y + 0.5f) - half_h;
        const float dy2s = dy * dy * dy_scale + 0.5f;
        uint8_t *row = c->rgb + (size_t)y * stride;
        for (int64_t x = 0; x < w; x++) {
            int vi = (int)(vig_x2[x] + dy2s);
            if (vi > 4095) vi = 4095;
            const uint32_t vf_q12 = vig_q12[vi];
            const uint8_t v = (uint8_t)(((uint32_t)base_lut[row[x]] * vf_q12 + 2048u) >> 12);
            row[x] = out_lut[v];
        }
    }
}

static void uv_lut_vig_rows(int64_t y_start, int64_t y_end, void *vctx) {
    const XumColorFxCtx *c = (const XumColorFxCtx *)vctx;
    const int64_t w = c->w;
    const size_t u_stride = c->u_stride;
    const size_t v_stride = c->v_stride;
    const uint8_t *lut = c->lut256;
    const float *vig_x2 = c->vig_x2;
    const uint16_t *vig_q12 = c->vig_q12;
    const float half_h = c->vig_half_h;
    const float dy_scale = c->vig_dy_scale;
    const int32_t lo = c->uv_lo;
    const int32_t hi = c->uv_hi;
    const int do_vig = c->do_vig;

    for (int64_t y = y_start; y < y_end; y++) {
        uint8_t *ru = c->u_p + (size_t)y * u_stride;
        uint8_t *rv = c->v_p + (size_t)y * v_stride;
        if (!do_vig) {
            for (int64_t x = 0; x < w; x++) {
                ru[x] = lut[ru[x]];
                rv[x] = lut[rv[x]];
            }
            continue;
        }
        const float dy = ((float)y + 0.5f) - half_h;
        const float dy2s = dy * dy * dy_scale + 0.5f;
        for (int64_t x = 0; x < w; x++) {
            int vi = (int)(vig_x2[x] + dy2s);
            if (vi > 4095) vi = 4095;
            const int32_t vf_q12 = (int32_t)vig_q12[vi];
            const int32_t su = (int32_t)lut[ru[x]] - 128;
            const int32_t sv = (int32_t)lut[rv[x]] - 128;
            const int32_t pu = su * vf_q12;
            const int32_t pv = sv * vf_q12;
            const int32_t du_o = (pu >= 0) ? ((pu + 2048) >> 12) : -((-pu + 2048) >> 12);
            const int32_t dv_o = (pv >= 0) ? ((pv + 2048) >> 12) : -((-pv + 2048) >> 12);
            ru[x] = clamp_range_i32(128 + du_o, lo, hi);
            rv[x] = clamp_range_i32(128 + dv_o, lo, hi);
        }
    }
}

static void grade_general_rows(int64_t y_start, int64_t y_end, void *vctx) {
    const XumColorFxCtx *c = (const XumColorFxCtx *)vctx;
    const int64_t w = c->w;
    const size_t stride = c->stride;
    const float *in_lut = c->in_lut;
    const float *gamma_lut = c->gamma_lut;
    const float *vig_x2 = c->vig_x2;
    const uint16_t *vig_q12 = c->vig_q12;
    const uint8_t *post_lut = c->post_lut;
    const float saturation = c->saturation;
    const float sep_amt = c->sep_amt;
    const float half_h = c->vig_half_h;
    const float dy_scale = c->vig_dy_scale;
    const int do_sat = c->do_sat;
    const int do_gam = c->do_gam;
    const int do_sep = c->do_sep;
    const int do_vig = c->do_vig;
    const int do_post_lut = c->do_post_lut;

    const int is_gray = (do_sat && fabsf(saturation) < 1e-6f && !do_sep);

    for (int64_t y = y_start; y < y_end; y++) {
        const float dy = ((float)y + 0.5f) - half_h;
        const float dy2s = dy * dy * dy_scale + 0.5f;
        uint8_t *row = c->rgb + (size_t)y * stride;

        if (is_gray) {
            for (int64_t x = 0; x < w; x++) {
                uint8_t *px = row + (size_t)x * 3u;
                float luma = 0.2126f * in_lut[px[0]] + 0.7152f * in_lut[px[1]] + 0.0722f * in_lut[px[2]];
                float v = clamp01_f32(luma);
                if (do_gam) {
                    int kv = (int)(v * 4095.0f + 0.5f);
                    if (kv < 0) kv = 0; else if (kv > 4095) kv = 4095;
                    v = gamma_lut[kv];
                }
                if (do_vig) {
                    int vi = (int)(vig_x2[x] + dy2s);
                    if (vi > 4095) vi = 4095;
                    v *= (float)vig_q12[vi] * (1.0f / 4096.0f);
                }
                uint8_t uv = clamp_u8_f32(v * 255.0f);
                if (do_post_lut) uv = post_lut[uv];
                px[0] = uv;
                px[1] = uv;
                px[2] = uv;
            }
            continue;
        }

        for (int64_t x = 0; x < w; x++) {
            uint8_t *px = row + (size_t)x * 3u;
            float r = in_lut[px[0]];
            float g = in_lut[px[1]];
            float b = in_lut[px[2]];

            if (do_sat) {
                float luma = 0.2126f * r + 0.7152f * g + 0.0722f * b;
                r = luma + (r - luma) * saturation;
                g = luma + (g - luma) * saturation;
                b = luma + (b - luma) * saturation;
            }

            r = clamp01_f32(r);
            g = clamp01_f32(g);
            b = clamp01_f32(b);

            if (do_gam) {
                int kr = (int)(r * 4095.0f + 0.5f);
                int kg = (int)(g * 4095.0f + 0.5f);
                int kb = (int)(b * 4095.0f + 0.5f);
                if (kr < 0) kr = 0; else if (kr > 4095) kr = 4095;
                if (kg < 0) kg = 0; else if (kg > 4095) kg = 4095;
                if (kb < 0) kb = 0; else if (kb > 4095) kb = 4095;
                r = gamma_lut[kr];
                g = gamma_lut[kg];
                b = gamma_lut[kb];
            }
            if (do_sep) {
                float sr = clamp01_f32(0.393f * r + 0.769f * g + 0.189f * b);
                float sg = clamp01_f32(0.349f * r + 0.686f * g + 0.168f * b);
                float sb = clamp01_f32(0.272f * r + 0.534f * g + 0.131f * b);
                r = r + (sr - r) * sep_amt;
                g = g + (sg - g) * sep_amt;
                b = b + (sb - b) * sep_amt;
            }
            if (do_vig) {
                int vi = (int)(vig_x2[x] + dy2s);
                if (vi > 4095) vi = 4095;
                float vig = (float)vig_q12[vi] * (1.0f / 4096.0f);
                r *= vig;
                g *= vig;
                b *= vig;
            }

            uint8_t ur = clamp_u8_f32(r * 255.0f);
            uint8_t ug = clamp_u8_f32(g * 255.0f);
            uint8_t ub = clamp_u8_f32(b * 255.0f);

            if (do_post_lut) {
                px[0] = post_lut[ur];
                px[1] = post_lut[ug];
                px[2] = post_lut[ub];
            } else {
                px[0] = ur;
                px[1] = ug;
                px[2] = ub;
            }
        }
    }
}

XUM_EXPORT int64_t xum_port_rgb24_grade_fx(uint8_t *rgb, int64_t w, int64_t h,
                                           float exposure, float contrast, float saturation, float gamma,
                                           float sharpen, float blur_radius, float vignette, float sepia,
                                           int64_t posterize_levels, int64_t invert) {
    if (!rgb || w <= 0 || h <= 0) return -1;

    const size_t stride = (size_t)w * 3u;
    const size_t total_bytes = stride * (size_t)h;
    const int use_mt = (w * h >= 32768);

    if (blur_radius >= 0.5f || sharpen > 0.001f) {
        uint8_t *scratch = xum_get_tls_fx_scratch(total_bytes);
        if (!scratch) return -2;

        XumSpatialFxCtx sctx;
        sctx.rgb = rgb;
        sctx.scratch = scratch;
        sctx.w = w;
        sctx.h = h;
        sctx.stride = stride;
        sctx.scratch_stride = stride;
        sctx.sharpen = sharpen;

        if (blur_radius >= 0.5f) {
            int64_t rad = (int64_t)(blur_radius + 0.5f);
            if (rad < 1) rad = 1;
            if (rad > 128) rad = 128;
            uint32_t win = (uint32_t)(2 * rad + 1);
            sctx.rad = rad;
            sctx.half_win = win >> 1;
            sctx.recip = (1ULL << 32) / (uint64_t)win + 1ULL;

            if (use_mt) {
                xum_port_parallel_for(h, 16, blur_h_rows, &sctx);
                xum_port_parallel_for(h, 16, blur_v_stripes, &sctx);
            } else {
                blur_h_rows(0, h, &sctx);
                blur_v_stripes(0, h, &sctx);
            }
        }

        if (sharpen > 0.001f) {
            memcpy(scratch, rgb, total_bytes);
            if (use_mt) {
                xum_port_parallel_for(h, 16, sharpen_rows, &sctx);
            } else {
                sharpen_rows(0, h, &sctx);
            }
        }

        xum_release_fx_scratch(scratch);
    }

    const int do_exp = (fabsf(exposure) > 1e-5f);
    const float exp_mul = do_exp ? powf(2.0f, exposure) : 1.0f;
    const int do_con = (fabsf(contrast - 1.0f) > 1e-5f);
    const int do_sat = (fabsf(saturation - 1.0f) > 1e-5f);
    const int do_gam = (fabsf(gamma - 1.0f) > 1e-5f);
    const float safe_gamma = (gamma > 0.05f) ? gamma : 0.05f;
    const float inv_gamma = 1.0f / safe_gamma;
    const float sep_amt = clamp01_f32(sepia);
    const int do_sep = (sep_amt > 0.0001f);
    const int do_vig = (vignette > 0.0001f);
    const int do_post = (posterize_levels >= 2);
    const float post_denom = do_post ? (float)(posterize_levels - 1) : 1.0f;
    const int do_inv = (invert != 0);

    if (!do_exp && !do_con && !do_sat && !do_gam && !do_sep && !do_vig && !do_post && !do_inv) {
        return 0;
    }

    const float inv255 = 1.0f / 255.0f;

    if (!do_sat && !do_sep && !do_vig) {
        uint8_t lut[256];
        for (int k = 0; k < 256; k++) {
            float v = (float)k * inv255;
            if (do_exp) v *= exp_mul;
            if (do_con) v = (v - 0.5f) * contrast + 0.5f;
            v = clamp01_f32(v);
            if (do_gam) v = powf(v, inv_gamma);
            if (do_post) v = floorf(clamp01_f32(v) * post_denom + 0.5f) / post_denom;
            if (do_inv) v = 1.0f - clamp01_f32(v);
            lut[k] = clamp_u8_f32(v * 255.0f);
        }
        XumColorFxCtx cctx;
        memset(&cctx, 0, sizeof(cctx));
        cctx.rgb = rgb;
        cctx.stride = stride;
        cctx.lut256 = lut;
        if (use_mt) {
            xum_port_parallel_for(h, 16, grade_lut_rows, &cctx);
        } else {
            grade_lut_rows(0, h, &cctx);
        }
        return 0;
    }

    if (!do_sat && !do_sep && do_vig) {
        uint8_t base_lut[256];
        for (int k = 0; k < 256; k++) {
            float v = (float)k * inv255;
            if (do_exp) v *= exp_mul;
            if (do_con) v = (v - 0.5f) * contrast + 0.5f;
            v = clamp01_f32(v);
            if (do_gam) v = powf(v, inv_gamma);
            base_lut[k] = clamp_u8_f32(v * 255.0f);
        }

        uint8_t post_lut[256];
        const int do_post_lut = (do_post || do_inv);
        if (do_post_lut) {
            for (int k = 0; k < 256; k++) {
                float v = (float)k * inv255;
                if (do_post) v = floorf(clamp01_f32(v) * post_denom + 0.5f) / post_denom;
                if (do_inv) v = 1.0f - clamp01_f32(v);
                post_lut[k] = clamp_u8_f32(v * 255.0f);
            }
        }

        float stack_vig_x2[4096];
        float *vig_x2 = stack_vig_x2;
        int heap_vig = 0;
        if (w > 4096) {
            vig_x2 = (float *)malloc((size_t)w * sizeof(float));
            if (!vig_x2) return -2;
            heap_vig = 1;
        }
        uint16_t vig_q12[4096];
        float vig_half_h = 0.0f, vig_dy_scale = 0.0f;
        init_cos4_vig(vignette, w, h, vig_q12, vig_x2, &vig_half_h, &vig_dy_scale);

        XumColorFxCtx cctx;
        memset(&cctx, 0, sizeof(cctx));
        cctx.rgb = rgb;
        cctx.w = w;
        cctx.h = h;
        cctx.stride = stride;
        cctx.lut256 = base_lut;
        cctx.post_lut = post_lut;
        cctx.vig_x2 = vig_x2;
        cctx.vig_q12 = vig_q12;
        cctx.vignette = vignette;
        cctx.vig_half_h = vig_half_h;
        cctx.vig_dy_scale = vig_dy_scale;
        cctx.do_post_lut = do_post_lut;

        if (use_mt) {
            xum_port_parallel_for(h, 16, grade_lut_vig_rows, &cctx);
        } else {
            grade_lut_vig_rows(0, h, &cctx);
        }
        if (heap_vig) free(vig_x2);
        return 0;
    }

    float in_lut[256];
    for (int k = 0; k < 256; k++) {
        float v = (float)k * inv255;
        if (do_exp) v *= exp_mul;
        if (do_con) v = (v - 0.5f) * contrast + 0.5f;
        in_lut[k] = v;
    }

    float gamma_lut[4096];
    if (do_gam) {
        for (int k = 0; k < 4096; k++) {
            gamma_lut[k] = powf((float)k / 4095.0f, inv_gamma);
        }
    }

    uint8_t post_lut[256];
    const int do_post_lut = (do_post || do_inv);
    if (do_post_lut) {
        for (int k = 0; k < 256; k++) {
            float v = (float)k * inv255;
            if (do_post) v = floorf(clamp01_f32(v) * post_denom + 0.5f) / post_denom;
            if (do_inv) v = 1.0f - clamp01_f32(v);
            post_lut[k] = clamp_u8_f32(v * 255.0f);
        }
    }

    float stack_vig_x2[4096];
    float *vig_x2 = stack_vig_x2;
    int heap_vig = 0;
    uint16_t vig_q12[4096];
    float vig_half_h = 0.0f, vig_dy_scale = 0.0f;
    if (do_vig) {
        if (w > 4096) {
            vig_x2 = (float *)malloc((size_t)w * sizeof(float));
            if (!vig_x2) return -2;
            heap_vig = 1;
        }
        init_cos4_vig(vignette, w, h, vig_q12, vig_x2, &vig_half_h, &vig_dy_scale);
    }

    XumColorFxCtx cctx;
    memset(&cctx, 0, sizeof(cctx));
    cctx.rgb = rgb;
    cctx.w = w;
    cctx.h = h;
    cctx.stride = stride;
    cctx.in_lut = in_lut;
    cctx.gamma_lut = gamma_lut;
    cctx.vig_x2 = vig_x2;
    cctx.vig_q12 = vig_q12;
    cctx.post_lut = post_lut;
    cctx.saturation = saturation;
    cctx.sep_amt = sep_amt;
    cctx.vignette = vignette;
    cctx.vig_half_h = vig_half_h;
    cctx.vig_dy_scale = vig_dy_scale;
    cctx.do_sat = do_sat;
    cctx.do_gam = do_gam;
    cctx.do_sep = do_sep;
    cctx.do_vig = do_vig;
    cctx.do_post_lut = do_post_lut;

    if (use_mt) {
        xum_port_parallel_for(h, 16, grade_general_rows, &cctx);
    } else {
        grade_general_rows(0, h, &cctx);
    }

    if (heap_vig) free(vig_x2);
    return 0;
}

XUM_INTERNAL int64_t xum_port_y8_grade_fx_mt(uint8_t *y_p, int32_t y_stride, int32_t w, int32_t h,
                                             int full_range,
                                             float exposure, float contrast, float gamma,
                                             float sharpen, float vignette,
                                             int64_t posterize_levels, int64_t invert) {
    if (!y_p || w <= 0 || h <= 0 || y_stride < w) return -1;

    const int use_mt = ((int64_t)w * (int64_t)h >= 32768);

    if (sharpen > 0.001f) {
        const size_t total_bytes = (size_t)w * (size_t)h;
        uint8_t *scratch = xum_get_tls_fx_scratch(total_bytes);
        if (!scratch) return -2;

        if (y_stride == w) {
            memcpy(scratch, y_p, total_bytes);
        } else {
            for (int32_t y = 0; y < h; y++) {
                memcpy(scratch + (size_t)y * (size_t)w,
                       y_p + (ptrdiff_t)y * (ptrdiff_t)y_stride,
                       (size_t)w);
            }
        }

        XumSpatialFxCtx sctx;
        sctx.rgb = y_p;
        sctx.scratch = scratch;
        sctx.w = w;
        sctx.h = h;
        sctx.stride = (size_t)y_stride;
        sctx.scratch_stride = (size_t)w;
        sctx.rad = 0;
        sctx.half_win = 0;
        sctx.recip = 0;
        sctx.sharpen = sharpen;

        if (use_mt) {
            xum_port_parallel_for(h, 16, sharpen_y8_rows, &sctx);
        } else {
            sharpen_y8_rows(0, h, &sctx);
        }
        xum_release_fx_scratch(scratch);
    }

    const int do_exp = (fabsf(exposure) > 1e-5f);
    const float exp_mul = do_exp ? powf(2.0f, exposure) : 1.0f;
    const int do_con = (fabsf(contrast - 1.0f) > 1e-5f);
    const int do_gam = (fabsf(gamma - 1.0f) > 1e-5f);
    const float safe_gamma = (gamma > 0.05f) ? gamma : 0.05f;
    const float inv_gamma = 1.0f / safe_gamma;
    const int do_vig = (vignette > 0.0001f);
    const int do_post = (posterize_levels >= 2);
    const float post_denom = do_post ? (float)(posterize_levels - 1) : 1.0f;
    const int do_inv = (invert != 0);

    if (!do_exp && !do_con && !do_gam && !do_vig && !do_post && !do_inv) {
        return 0;
    }

    const int is_full = ((full_range & 1) != 0);
    const int is_ff_eq = ((full_range & 2) != 0);
    const float y_min = is_full ? 0.0f : 16.0f;
    const float y_span = is_full ? 255.0f : 219.0f;
    const float inv_y_span = 1.0f / y_span;
    const int32_t lo_i = is_full ? 0 : 16;
    const int32_t hi_i = is_full ? 255 : 235;
    const float ff_bright = exposure * 0.5f;

    if (!do_vig) {
        uint8_t y_lut[256];
        for (int k = 0; k < 256; k++) {
            float v = clamp01_f32(((float)k - y_min) * inv_y_span);
            if (is_ff_eq) {
                if (do_con) v = (v - 0.5f) * contrast + 0.5f;
                if (do_exp) v += ff_bright;
            } else {
                if (do_exp) v *= exp_mul;
                if (do_con) v = (v - 0.5f) * contrast + 0.5f;
            }
            v = clamp01_f32(v);
            if (do_gam) v = powf(v, inv_gamma);
            if (do_post) v = floorf(clamp01_f32(v) * post_denom + 0.5f) / post_denom;
            if (do_inv) v = 1.0f - clamp01_f32(v);
            const int32_t q = (int32_t)(y_min + clamp01_f32(v) * y_span + 0.5f);
            y_lut[k] = clamp_range_i32(q, lo_i, hi_i);
        }

        XumColorFxCtx cctx;
        memset(&cctx, 0, sizeof(cctx));
        cctx.rgb = y_p;
        cctx.w = w;
        cctx.stride = (size_t)y_stride;
        cctx.lut256 = y_lut;
        if (use_mt) {
            xum_port_parallel_for(h, 16, y8_lut_rows, &cctx);
        } else {
            y8_lut_rows(0, h, &cctx);
        }
        return 0;
    }

    uint8_t base_lut[256];
    uint8_t out_lut[256];
    for (int k = 0; k < 256; k++) {
        float v = clamp01_f32(((float)k - y_min) * inv_y_span);
        if (is_ff_eq) {
            if (do_con) v = (v - 0.5f) * contrast + 0.5f;
            if (do_exp) v += ff_bright;
        } else {
            if (do_exp) v *= exp_mul;
            if (do_con) v = (v - 0.5f) * contrast + 0.5f;
        }
        v = clamp01_f32(v);
        if (do_gam) v = powf(v, inv_gamma);
        base_lut[k] = clamp_u8_f32(v * 255.0f);
    }
    const float inv255 = 1.0f / 255.0f;
    for (int k = 0; k < 256; k++) {
        float v = (float)k * inv255;
        if (do_post) v = floorf(clamp01_f32(v) * post_denom + 0.5f) / post_denom;
        if (do_inv) v = 1.0f - clamp01_f32(v);
        const int32_t q = (int32_t)(y_min + clamp01_f32(v) * y_span + 0.5f);
        out_lut[k] = clamp_range_i32(q, lo_i, hi_i);
    }

    float stack_vig_x2[4096];
    float *vig_x2 = stack_vig_x2;
    int heap_vig = 0;
    if (w > 4096) {
        vig_x2 = (float *)malloc((size_t)w * sizeof(float));
        if (!vig_x2) return -2;
        heap_vig = 1;
    }
    uint16_t vig_q12[4096];
    float vig_half_h = 0.0f, vig_dy_scale = 0.0f;
    init_cos4_vig(vignette, w, h, vig_q12, vig_x2, &vig_half_h, &vig_dy_scale);

    XumColorFxCtx cctx;
    memset(&cctx, 0, sizeof(cctx));
    cctx.rgb = y_p;
    cctx.w = w;
    cctx.h = h;
    cctx.stride = (size_t)y_stride;
    cctx.lut256 = base_lut;
    cctx.post_lut = out_lut;
    cctx.vig_x2 = vig_x2;
    cctx.vig_q12 = vig_q12;
    cctx.vignette = vignette;
    cctx.vig_half_h = vig_half_h;
    cctx.vig_dy_scale = vig_dy_scale;

    if (use_mt) {
        xum_port_parallel_for(h, 16, y8_lut_vig_rows, &cctx);
    } else {
        y8_lut_vig_rows(0, h, &cctx);
    }

    if (heap_vig) free(vig_x2);
    return 0;
}

XUM_INTERNAL int64_t xum_port_yuv420p_grade_fx_mt(uint8_t *y_p, int32_t y_stride,
                                                  uint8_t *u_p, int32_t u_stride,
                                                  uint8_t *v_p, int32_t v_stride,
                                                  int32_t w, int32_t h,
                                                  int range_flags,
                                                  float exposure, float contrast,
                                                  float saturation, float gamma,
                                                  float sharpen, float vignette,
                                                  int64_t posterize_levels, int64_t invert) {
    if (!y_p || !u_p || !v_p || w <= 0 || h <= 0 || y_stride < w) return -1;

    int64_t y_rc = xum_port_y8_grade_fx_mt(y_p, y_stride, w, h, range_flags,
                                           exposure, contrast, gamma, sharpen, vignette,
                                           posterize_levels, invert);
    if (y_rc != 0) return y_rc;

    const int32_t cw = (w + 1) >> 1;
    const int32_t ch = (h + 1) >> 1;
    if (u_stride < cw || v_stride < cw) return -1;

    if (fabsf(saturation) < 1e-6f) {
        for (int32_t cy = 0; cy < ch; cy++) {
            memset(u_p + (ptrdiff_t)cy * (ptrdiff_t)u_stride, 128, (size_t)cw);
            memset(v_p + (ptrdiff_t)cy * (ptrdiff_t)v_stride, 128, (size_t)cw);
        }
        return 0;
    }

    const int do_sat = (fabsf(saturation - 1.0f) > 1e-5f);
    const int do_inv = (invert != 0);
    const int do_vig = (vignette > 0.0001f);
    if (!do_sat && !do_inv && !do_vig) {
        return 0;
    }

    const int is_full = ((range_flags & 1) != 0);
    const int32_t uv_lo = is_full ? 0 : 16;
    const int32_t uv_hi = is_full ? 255 : 240;

    uint8_t uv_lut[256];
    for (int k = 0; k < 256; k++) {
        float d = (float)k - 128.0f;
        if (do_inv) d = -d;
        if (do_sat) d *= saturation;
        int32_t q = (int32_t)lroundf(128.0f + d);
        uv_lut[k] = do_vig ? clamp_range_i32(q, 0, 255) : clamp_range_i32(q, uv_lo, uv_hi);
    }

    float stack_vig_x2[2048];
    float *vig_x2 = stack_vig_x2;
    int heap_vig = 0;
    uint16_t vig_q12[4096];
    float vig_half_h = 0.0f, vig_dy_scale = 0.0f;
    if (do_vig) {
        if (cw > 2048) {
            vig_x2 = (float *)malloc((size_t)cw * sizeof(float));
            if (!vig_x2) return -2;
            heap_vig = 1;
        }
        init_cos4_vig(vignette, cw, ch, vig_q12, vig_x2, &vig_half_h, &vig_dy_scale);
    }

    XumColorFxCtx cctx;
    memset(&cctx, 0, sizeof(cctx));
    cctx.u_p = u_p;
    cctx.v_p = v_p;
    cctx.w = cw;
    cctx.h = ch;
    cctx.u_stride = (size_t)u_stride;
    cctx.v_stride = (size_t)v_stride;
    cctx.lut256 = uv_lut;
    cctx.vig_x2 = vig_x2;
    cctx.vig_q12 = vig_q12;
    cctx.vignette = vignette;
    cctx.vig_half_h = vig_half_h;
    cctx.vig_dy_scale = vig_dy_scale;
    cctx.uv_lo = uv_lo;
    cctx.uv_hi = uv_hi;
    cctx.do_vig = do_vig;

    if ((int64_t)cw * (int64_t)ch >= 32768) {
        xum_port_parallel_for(ch, 16, uv_lut_vig_rows, &cctx);
    } else {
        uv_lut_vig_rows(0, ch, &cctx);
    }

    if (heap_vig) free(vig_x2);
    return 0;
}

XUM_EXPORT int64_t xum_port_rgb24_mad_x10000(const uint8_t *a_rgb, const uint8_t *b_rgb,
                                             int64_t w, int64_t h) {
    if (!a_rgb || !b_rgb || w <= 0 || h <= 0) return -1;
    uint64_t total_bytes = (uint64_t)w * (uint64_t)h * 3u;
    uint64_t sum_abs = 0;
    uint64_t i = 0;

#if XUM_HAVE_NEON
    uint64x2_t acc64 = vdupq_n_u64(0);
    while (i + 16u <= total_bytes) {
        uint64_t rem_vecs = (total_bytes - i) >> 4;
        uint64_t blk = (rem_vecs > 4096u) ? 4096u : rem_vecs;
        uint32x4_t acc32 = vdupq_n_u32(0);
        for (uint64_t k = 0; k < blk; k++) {
            uint8x16_t va = vld1q_u8(a_rgb + i);
            uint8x16_t vb = vld1q_u8(b_rgb + i);
            uint8x16_t vd = vabdq_u8(va, vb);
            acc32 = vpadalq_u16(acc32, vpaddlq_u8(vd));
            i += 16u;
        }
        acc64 = vpadalq_u32(acc64, acc32);
    }
    sum_abs += vgetq_lane_u64(acc64, 0) + vgetq_lane_u64(acc64, 1);
#elif XUM_HAVE_SSE2
    __m128i acc64 = _mm_setzero_si128();
    while (i + 16u <= total_bytes) {
        __m128i va = _mm_loadu_si128((const __m128i *)(const void *)(a_rgb + i));
        __m128i vb = _mm_loadu_si128((const __m128i *)(const void *)(b_rgb + i));
        acc64 = _mm_add_epi64(acc64, _mm_sad_epu8(va, vb));
        i += 16u;
    }
    uint64_t lanes[2];
    _mm_storeu_si128((__m128i *)(void *)lanes, acc64);
    sum_abs += lanes[0] + lanes[1];
#endif

    for (; i < total_bytes; i++) {
        int diff = (int)a_rgb[i] - (int)b_rgb[i];
        sum_abs += (uint64_t)(diff < 0 ? -diff : diff);
    }
    double mad = (double)sum_abs / (double)total_bytes;
    return (int64_t)(mad * 10000.0 + 0.5);
}

// ===================== Portable C11 SIMD RGB24 <-> RGBA32 =====================

typedef struct {
    const uint8_t *src;
    uint8_t       *dst;
} XumPixPackCtx;

static void rgb24_to_rgba32_range(int64_t start, int64_t end, void *vctx) {
    const XumPixPackCtx *c = (const XumPixPackCtx *)vctx;
    const uint8_t *src = c->src + (size_t)start * 3u;
    uint8_t *dst = c->dst + (size_t)start * 4u;
    int64_t n = end - start;
    int64_t i = 0;

#if XUM_HAVE_NEON
    const uint8x16_t alpha = vdupq_n_u8(255);
    for (; i + 16 <= n; i += 16) {
        uint8x16x3_t v = vld3q_u8(src);
        uint8x16x4_t out;
        out.val[0] = v.val[0];
        out.val[1] = v.val[1];
        out.val[2] = v.val[2];
        out.val[3] = alpha;
        vst4q_u8(dst, out);
        src += 48;
        dst += 64;
    }
#endif

    for (; i + 4 <= n; i += 4) {
        dst[0]  = src[0];  dst[1]  = src[1];  dst[2]  = src[2];  dst[3]  = 255;
        dst[4]  = src[3];  dst[5]  = src[4];  dst[6]  = src[5];  dst[7]  = 255;
        dst[8]  = src[6];  dst[9]  = src[7];  dst[10] = src[8];  dst[11] = 255;
        dst[12] = src[9];  dst[13] = src[10]; dst[14] = src[11]; dst[15] = 255;
        src += 12;
        dst += 16;
    }
    for (; i < n; i++) {
        dst[0] = src[0];
        dst[1] = src[1];
        dst[2] = src[2];
        dst[3] = 255;
        src += 3;
        dst += 4;
    }
}

static void rgba32_to_rgb24_range(int64_t start, int64_t end, void *vctx) {
    const XumPixPackCtx *c = (const XumPixPackCtx *)vctx;
    const uint8_t *src = c->src + (size_t)start * 4u;
    uint8_t *dst = c->dst + (size_t)start * 3u;
    int64_t n = end - start;
    int64_t i = 0;

#if XUM_HAVE_NEON
    for (; i + 16 <= n; i += 16) {
        uint8x16x4_t v = vld4q_u8(src);
        uint8x16x3_t out;
        out.val[0] = v.val[0];
        out.val[1] = v.val[1];
        out.val[2] = v.val[2];
        vst3q_u8(dst, out);
        src += 64;
        dst += 48;
    }
#endif

    for (; i + 4 <= n; i += 4) {
        dst[0] = src[0];  dst[1] = src[1];  dst[2]  = src[2];
        dst[3] = src[4];  dst[4] = src[5];  dst[5]  = src[6];
        dst[6] = src[8];  dst[7] = src[9];  dst[8]  = src[10];
        dst[9] = src[12]; dst[10] = src[13]; dst[11] = src[14];
        src += 16;
        dst += 12;
    }
    for (; i < n; i++) {
        dst[0] = src[0];
        dst[1] = src[1];
        dst[2] = src[2];
        src += 4;
        dst += 3;
    }
}

XUM_EXPORT int64_t xum_port_rgb24_to_rgba32(const uint8_t *src_rgb, uint8_t *dst_rgba, int64_t num_pixels) {
    if (!src_rgb || !dst_rgba || num_pixels < 0) return -1;
    if (num_pixels == 0) return 0;

    XumPixPackCtx ctx;
    ctx.src = src_rgb;
    ctx.dst = dst_rgba;
    if (num_pixels >= 262144) {
        xum_port_parallel_for(num_pixels, 32768, rgb24_to_rgba32_range, &ctx);
    } else {
        rgb24_to_rgba32_range(0, num_pixels, &ctx);
    }
    return 0;
}

XUM_EXPORT int64_t xum_port_rgba32_to_rgb24(const uint8_t *src_rgba, uint8_t *dst_rgb, int64_t num_pixels) {
    if (!src_rgba || !dst_rgb || num_pixels < 0) return -1;
    if (num_pixels == 0) return 0;

    XumPixPackCtx ctx;
    ctx.src = src_rgba;
    ctx.dst = dst_rgb;
    if (num_pixels >= 262144) {
        xum_port_parallel_for(num_pixels, 32768, rgba32_to_rgb24_range, &ctx);
    } else {
        rgba32_to_rgb24_range(0, num_pixels, &ctx);
    }
    return 0;
}

typedef struct {
    const uint8_t *a;
    const uint8_t *b;
    uint8_t       *dst;
    uint16_t       wa;
    uint16_t       wb;
} XumLerpU8Ctx;

static void rgb24_lerp_range(int64_t start, int64_t end, void *vctx) {
    const XumLerpU8Ctx *c = (const XumLerpU8Ctx *)vctx;
    const uint8_t *a = c->a + (size_t)start;
    const uint8_t *b = c->b ? (c->b + (size_t)start) : NULL;
    uint8_t *dst = c->dst + (size_t)start;
    const uint32_t wa = c->wa;
    const uint32_t wb = c->wb;
    int64_t n = end - start;
    int64_t i = 0;

    if (b) {
#if XUM_HAVE_NEON
        if (wa <= 255u && wb <= 255u) {
            const uint8x8_t vwa = vdup_n_u8((uint8_t)wa);
            const uint8x8_t vwb = vdup_n_u8((uint8_t)wb);
            for (; i + 16 <= n; i += 16) {
                uint8x16_t va = vld1q_u8(a + i);
                uint8x16_t vb = vld1q_u8(b + i);
                uint16x8_t lo = vmull_u8(vget_low_u8(va), vwa);
                lo = vmlal_u8(lo, vget_low_u8(vb), vwb);
                uint16x8_t hi = vmull_u8(vget_high_u8(va), vwa);
                hi = vmlal_u8(hi, vget_high_u8(vb), vwb);
                vst1q_u8(dst + i, vcombine_u8(vshrn_n_u16(lo, 8), vshrn_n_u16(hi, 8)));
            }
        }
#elif XUM_HAVE_SSE2
        {
            const __m128i zero = _mm_setzero_si128();
            const __m128i vwa = _mm_set1_epi16((int16_t)wa);
            const __m128i vwb = _mm_set1_epi16((int16_t)wb);
            for (; i + 8 <= n; i += 8) {
                __m128i va = _mm_unpacklo_epi8(_mm_loadl_epi64((const __m128i *)(const void *)(a + i)), zero);
                __m128i vb = _mm_unpacklo_epi8(_mm_loadl_epi64((const __m128i *)(const void *)(b + i)), zero);
                __m128i sum = _mm_add_epi16(_mm_mullo_epi16(va, vwa), _mm_mullo_epi16(vb, vwb));
                _mm_storel_epi64((__m128i *)(void *)(dst + i), _mm_packus_epi16(_mm_srli_epi16(sum, 8), zero));
            }
        }
#endif
        for (; i < n; i++) {
            dst[i] = (uint8_t)(((uint32_t)a[i] * wa + (uint32_t)b[i] * wb) >> 8);
        }
    } else {
#if XUM_HAVE_NEON
        if (wb <= 255u) {
            const uint8x8_t vwb = vdup_n_u8((uint8_t)wb);
            for (; i + 16 <= n; i += 16) {
                uint8x16_t va = vld1q_u8(a + i);
                uint16x8_t lo = vmull_u8(vget_low_u8(va), vwb);
                uint16x8_t hi = vmull_u8(vget_high_u8(va), vwb);
                vst1q_u8(dst + i, vcombine_u8(vshrn_n_u16(lo, 8), vshrn_n_u16(hi, 8)));
            }
        }
#elif XUM_HAVE_SSE2
        {
            const __m128i zero = _mm_setzero_si128();
            const __m128i vwb = _mm_set1_epi16((int16_t)wb);
            for (; i + 8 <= n; i += 8) {
                __m128i va = _mm_unpacklo_epi8(_mm_loadl_epi64((const __m128i *)(const void *)(a + i)), zero);
                __m128i prod = _mm_srli_epi16(_mm_mullo_epi16(va, vwb), 8);
                _mm_storel_epi64((__m128i *)(void *)(dst + i), _mm_packus_epi16(prod, zero));
            }
        }
#endif
        for (; i < n; i++) {
            dst[i] = (uint8_t)(((uint32_t)a[i] * wb) >> 8);
        }
    }
}

XUM_EXPORT int64_t xum_port_rgb24_lerp(const uint8_t *a_rgb, const uint8_t *b_rgb,
                                       uint8_t *dst_rgb, int64_t nbytes, int64_t wb_q8) {
    if (!a_rgb || !dst_rgb || nbytes < 0) return -1;
    if (nbytes == 0) return 0;
    if (wb_q8 < 0) wb_q8 = 0;
    if (wb_q8 > 256) wb_q8 = 256;
    if (b_rgb) {
        if (wb_q8 == 0) {
            if (dst_rgb != a_rgb) memcpy(dst_rgb, a_rgb, (size_t)nbytes);
            return 0;
        }
        if (wb_q8 == 256) {
            if (dst_rgb != b_rgb) memcpy(dst_rgb, b_rgb, (size_t)nbytes);
            return 0;
        }
    } else {
        if (wb_q8 == 0) {
            memset(dst_rgb, 0, (size_t)nbytes);
            return 0;
        }
        if (wb_q8 == 256) {
            if (dst_rgb != a_rgb) memcpy(dst_rgb, a_rgb, (size_t)nbytes);
            return 0;
        }
    }
    XumLerpU8Ctx ctx;
    ctx.a = a_rgb;
    ctx.b = b_rgb;
    ctx.dst = dst_rgb;
    ctx.wb = (uint16_t)wb_q8;
    ctx.wa = (uint16_t)(256 - wb_q8);
    if (nbytes >= 524288) {
        xum_port_parallel_for(nbytes, 65536, rgb24_lerp_range, &ctx);
    } else {
        rgb24_lerp_range(0, nbytes, &ctx);
    }
    return 0;
}

XUM_EXPORT int64_t xum_port_stdin_to_file(const char *path) {
    if (!path || path[0] == '\0') return -1;
#if XUM_OS_WINDOWS
    (void)_setmode(_fileno(stdin), _O_BINARY);
#endif
    FILE *fp = xum_fopen(path, "wb");
    if (!fp) return -2;
    uint8_t *buf = (uint8_t *)malloc(65536u);
    if (!buf) {
        fclose(fp);
        return -3;
    }
    int64_t total = 0;
    while (1) {
        size_t nr = fread(buf, 1, 65536u, stdin);
        if (nr > 0) {
            if (fwrite(buf, 1, nr, fp) != nr) {
                free(buf);
                fclose(fp);
                return -4;
            }
            total += (int64_t)nr;
        }
        if (nr < 65536u) break;
    }
    free(buf);
    fclose(fp);
    return total;
}

XUM_EXPORT int64_t xum_port_file_to_stdout(const char *path) {
    if (!path || path[0] == '\0') return -1;
#if XUM_OS_WINDOWS
    (void)_setmode(_fileno(stdout), _O_BINARY);
#endif
    FILE *fp = xum_fopen(path, "rb");
    if (!fp) return -2;
    uint8_t *buf = (uint8_t *)malloc(65536u);
    if (!buf) {
        fclose(fp);
        return -3;
    }
    int64_t total = 0;
    while (1) {
        size_t nr = fread(buf, 1, 65536u, fp);
        if (nr > 0) {
            if (fwrite(buf, 1, nr, stdout) != nr) {
                free(buf);
                fclose(fp);
                return -4;
            }
            total += (int64_t)nr;
        }
        if (nr < 65536u) break;
    }
    (void)fflush(stdout);
    free(buf);
    fclose(fp);
    return total;
}

XUM_EXPORT int64_t xum_port_stdin_read(uint8_t *buf, int64_t len) {
    if (len == 0) return 0;
    if (!buf || len < 0) return -1;
#if XUM_OS_WINDOWS
    static int in_bin = 0;
    if (!in_bin) {
        (void)_setmode(0, _O_BINARY);
        in_bin = 1;
    }
    int64_t got = 0;
    while (got < len) {
        int64_t rem = len - got;
        unsigned int chunk = rem > (int64_t)(1u << 30) ? (1u << 30) : (unsigned int)rem;
        int nr = _read(0, buf + got, chunk);
        if (nr < 0) return -2;
        if (nr == 0) break;
        got += (int64_t)nr;
    }
    return got;
#else
    int64_t got = 0;
    while (got < len) {
        int64_t rem = len - got;
        ssize_t nr = read(0, buf + got, (size_t)rem);
        if (nr < 0) {
            if (errno == EINTR) continue;
            return -2;
        }
        if (nr == 0) break;
        got += (int64_t)nr;
    }
    return got;
#endif
}

XUM_EXPORT int64_t xum_port_stdout_write(const uint8_t *buf, int64_t len) {
    if (len == 0) return 0;
    if (!buf || len < 0) return -1;
#if XUM_OS_WINDOWS
    static int out_bin = 0;
    if (!out_bin) {
        (void)_setmode(1, _O_BINARY);
        out_bin = 1;
    }
    int64_t sent = 0;
    while (sent < len) {
        int64_t rem = len - sent;
        unsigned int chunk = rem > (int64_t)(1u << 30) ? (1u << 30) : (unsigned int)rem;
        int nw = _write(1, buf + sent, chunk);
        if (nw <= 0) return -2;
        sent += (int64_t)nw;
    }
    return sent;
#else
    int64_t sent = 0;
    while (sent < len) {
        int64_t rem = len - sent;
        ssize_t nw = write(1, buf + sent, (size_t)rem);
        if (nw < 0) {
            if (errno == EINTR) continue;
            return -2;
        }
        if (nw == 0) return -2;
        sent += (int64_t)nw;
    }
    return sent;
#endif
}

// ===================== Hardware-Accelerated SHA-256 & 8x8 SSIM =====================

static const uint32_t kXumSha256K[64] = {
    0x428a2f98u, 0x71374491u, 0xb5c0fbcfu, 0xe9b5dba5u, 0x3956c25bu, 0x59f111f1u, 0x923f82a4u, 0xab1c5ed5u,
    0xd807aa98u, 0x12835b01u, 0x243185beu, 0x550c7dc3u, 0x72be5d74u, 0x80deb1feu, 0x9bdc06a7u, 0xc19bf174u,
    0xe49b69c1u, 0xefbe4786u, 0x0fc19dc6u, 0x240ca1ccu, 0x2de92c6fu, 0x4a7484aau, 0x5cb0a9dcu, 0x76f988dau,
    0x983e5152u, 0xa831c66du, 0xb00327c8u, 0xbf597fc7u, 0xc6e00bf3u, 0xd5a79147u, 0x06ca6351u, 0x14292967u,
    0x27b70a85u, 0x2e1b2138u, 0x4d2c6dfcu, 0x53380d13u, 0x650a7354u, 0x766a0abbu, 0x81c2c92eu, 0x92722c85u,
    0xa2bfe8a1u, 0xa81a664bu, 0xc24b8b70u, 0xc76c51a3u, 0xd192e819u, 0xd6990624u, 0xf40e3585u, 0x106aa070u,
    0x19a4c116u, 0x1e376c08u, 0x2748774cu, 0x34b0bcb5u, 0x391c0cb3u, 0x4ed8aa4au, 0x5b9cca4fu, 0x682e6ff3u,
    0x748f82eeu, 0x78a5636fu, 0x84c87814u, 0x8cc70208u, 0x90befffau, 0xa4506cebu, 0xbef9a3f7u, 0xc67178f2u
};

typedef struct {
    uint32_t h[8];
    uint64_t total_bytes;
    uint32_t buf_len;
    uint32_t pad;
    uint8_t  block[64];
} XumSha256Ctx;

_Static_assert(sizeof(XumSha256Ctx) <= 128, "XumSha256Ctx must fit in 128-byte state");

static void xum_sha256_blocks(uint32_t h[8], const uint8_t *data, size_t num_blocks) {
#if (defined(__ARM_FEATURE_SHA2) || defined(__ARM_FEATURE_CRYPTO)) && XUM_HAVE_NEON
    uint32x4_t abcd = vld1q_u32(&h[0]);
    uint32x4_t efgh = vld1q_u32(&h[4]);
    for (size_t b = 0; b < num_blocks; b++, data += 64u) {
        uint32x4_t abcd_save = abcd;
        uint32x4_t efgh_save = efgh;

        uint32x4_t m0 = vreinterpretq_u32_u8(vrev32q_u8(vld1q_u8(data + 0u)));
        uint32x4_t m1 = vreinterpretq_u32_u8(vrev32q_u8(vld1q_u8(data + 16u)));
        uint32x4_t m2 = vreinterpretq_u32_u8(vrev32q_u8(vld1q_u8(data + 32u)));
        uint32x4_t m3 = vreinterpretq_u32_u8(vrev32q_u8(vld1q_u8(data + 48u)));
        uint32x4_t wk, tmp;

        #define XUM_SHA256_ROUND4(msg_cur, k_off) \
            wk = vaddq_u32((msg_cur), vld1q_u32(&kXumSha256K[(k_off)])); \
            tmp = abcd; \
            abcd = vsha256hq_u32(abcd, efgh, wk); \
            efgh = vsha256h2q_u32(efgh, tmp, wk)

        #define XUM_SHA256_SCHED(ma, mb, mc, md) \
            (ma) = vsha256su1q_u32(vsha256su0q_u32((ma), (mb)), (mc), (md))

        XUM_SHA256_ROUND4(m0,  0); XUM_SHA256_SCHED(m0, m1, m2, m3);
        XUM_SHA256_ROUND4(m1,  4); XUM_SHA256_SCHED(m1, m2, m3, m0);
        XUM_SHA256_ROUND4(m2,  8); XUM_SHA256_SCHED(m2, m3, m0, m1);
        XUM_SHA256_ROUND4(m3, 12); XUM_SHA256_SCHED(m3, m0, m1, m2);
        XUM_SHA256_ROUND4(m0, 16); XUM_SHA256_SCHED(m0, m1, m2, m3);
        XUM_SHA256_ROUND4(m1, 20); XUM_SHA256_SCHED(m1, m2, m3, m0);
        XUM_SHA256_ROUND4(m2, 24); XUM_SHA256_SCHED(m2, m3, m0, m1);
        XUM_SHA256_ROUND4(m3, 28); XUM_SHA256_SCHED(m3, m0, m1, m2);
        XUM_SHA256_ROUND4(m0, 32); XUM_SHA256_SCHED(m0, m1, m2, m3);
        XUM_SHA256_ROUND4(m1, 36); XUM_SHA256_SCHED(m1, m2, m3, m0);
        XUM_SHA256_ROUND4(m2, 40); XUM_SHA256_SCHED(m2, m3, m0, m1);
        XUM_SHA256_ROUND4(m3, 44); XUM_SHA256_SCHED(m3, m0, m1, m2);
        XUM_SHA256_ROUND4(m0, 48);
        XUM_SHA256_ROUND4(m1, 52);
        XUM_SHA256_ROUND4(m2, 56);
        XUM_SHA256_ROUND4(m3, 60);

        #undef XUM_SHA256_ROUND4
        #undef XUM_SHA256_SCHED

        abcd = vaddq_u32(abcd, abcd_save);
        efgh = vaddq_u32(efgh, efgh_save);
    }
    vst1q_u32(&h[0], abcd);
    vst1q_u32(&h[4], efgh);
#else
    #define XUM_ROTR32(x, n) (((uint32_t)(x) >> (n)) | ((uint32_t)(x) << (32u - (n))))
    for (size_t b = 0; b < num_blocks; b++, data += 64u) {
        uint32_t w[64];
        for (int i = 0; i < 16; i++) {
            size_t j = (size_t)i * 4u;
            w[i] = ((uint32_t)data[j] << 24) |
                   ((uint32_t)data[j + 1u] << 16) |
                   ((uint32_t)data[j + 2u] << 8) |
                   ((uint32_t)data[j + 3u]);
        }
        for (int i = 16; i < 64; i++) {
            uint32_t s0 = XUM_ROTR32(w[i - 15], 7) ^ XUM_ROTR32(w[i - 15], 18) ^ (w[i - 15] >> 3);
            uint32_t s1 = XUM_ROTR32(w[i - 2], 17) ^ XUM_ROTR32(w[i - 2], 19) ^ (w[i - 2] >> 10);
            w[i] = w[i - 16] + s0 + w[i - 7] + s1;
        }
        uint32_t a = h[0], bb = h[1], c = h[2], d = h[3];
        uint32_t e = h[4], f = h[5], g = h[6], hh = h[7];
        for (int i = 0; i < 64; i++) {
            uint32_t S1 = XUM_ROTR32(e, 6) ^ XUM_ROTR32(e, 11) ^ XUM_ROTR32(e, 25);
            uint32_t ch = (e & f) ^ ((~e) & g);
            uint32_t t1 = hh + S1 + ch + kXumSha256K[i] + w[i];
            uint32_t S0 = XUM_ROTR32(a, 2) ^ XUM_ROTR32(a, 13) ^ XUM_ROTR32(a, 22);
            uint32_t maj = (a & bb) ^ (a & c) ^ (bb & c);
            uint32_t t2 = S0 + maj;
            hh = g; g = f; f = e; e = d + t1;
            d = c; c = bb; bb = a; a = t1 + t2;
        }
        h[0] += a; h[1] += bb; h[2] += c; h[3] += d;
        h[4] += e; h[5] += f;  h[6] += g; h[7] += hh;
    }
    #undef XUM_ROTR32
#endif
}

XUM_EXPORT void xum_port_sha256_init(void *state) {
    if (!state) return;
    XumSha256Ctx ctx;
    memset(&ctx, 0, sizeof(ctx));
    ctx.h[0] = 0x6a09e667u;
    ctx.h[1] = 0xbb67ae85u;
    ctx.h[2] = 0x3c6ef372u;
    ctx.h[3] = 0xa54ff53au;
    ctx.h[4] = 0x510e527fu;
    ctx.h[5] = 0x9b05688cu;
    ctx.h[6] = 0x1f83d9abu;
    ctx.h[7] = 0x5be0cd19u;
    memcpy(state, &ctx, sizeof(ctx));
}

XUM_EXPORT void xum_port_sha256_update(void *state, const uint8_t *data, int64_t len) {
    if (!state || !data || len <= 0) return;
    XumSha256Ctx ctx;
    memcpy(&ctx, state, sizeof(ctx));

    size_t rem = (size_t)len;
    ctx.total_bytes += (uint64_t)rem;

    if (ctx.buf_len > 0u) {
        size_t take = 64u - (size_t)ctx.buf_len;
        if (take > rem) take = rem;
        memcpy(ctx.block + ctx.buf_len, data, take);
        ctx.buf_len += (uint32_t)take;
        data += take;
        rem -= take;
        if (ctx.buf_len == 64u) {
            xum_sha256_blocks(ctx.h, ctx.block, 1u);
            ctx.buf_len = 0u;
        }
    }
    if (rem >= 64u) {
        size_t nblocks = rem >> 6;
        xum_sha256_blocks(ctx.h, data, nblocks);
        size_t consumed = nblocks << 6;
        data += consumed;
        rem -= consumed;
    }
    if (rem > 0u) {
        memcpy(ctx.block, data, rem);
        ctx.buf_len = (uint32_t)rem;
    }
    memcpy(state, &ctx, sizeof(ctx));
}

XUM_EXPORT int64_t xum_port_sha256_final_hex(void *state, char *out_hex65) {
    if (!state || !out_hex65) return -1;
    XumSha256Ctx ctx;
    memcpy(&ctx, state, sizeof(ctx));

    uint64_t bit_len = ctx.total_bytes * 8ULL;
    uint8_t pad[128];
    memset(pad, 0, sizeof(pad));
    pad[0] = 0x80u;
    size_t pad_len = (ctx.buf_len < 56u) ? (56u - (size_t)ctx.buf_len) : (120u - (size_t)ctx.buf_len);
    for (int i = 0; i < 8; i++) {
        pad[pad_len + (size_t)i] = (uint8_t)((bit_len >> (56 - i * 8)) & 0xFFu);
    }

    size_t total_tail = (size_t)ctx.buf_len + pad_len + 8u;
    uint8_t tail_blocks[128];
    if (ctx.buf_len > 0u) {
        memcpy(tail_blocks, ctx.block, ctx.buf_len);
    }
    memcpy(tail_blocks + ctx.buf_len, pad, pad_len + 8u);
    xum_sha256_blocks(ctx.h, tail_blocks, total_tail >> 6);

    static const char kHexDigits[17] = "0123456789abcdef";
    for (int i = 0; i < 8; i++) {
        uint32_t w = ctx.h[i];
        for (int b = 0; b < 4; b++) {
            uint8_t byte_v = (uint8_t)((w >> (24 - b * 8)) & 0xFFu);
            size_t pos = (size_t)(i * 8 + b * 2);
            out_hex65[pos]     = kHexDigits[byte_v >> 4];
            out_hex65[pos + 1] = kHexDigits[byte_v & 0x0Fu];
        }
    }
    out_hex65[64] = '\0';
    memcpy(state, &ctx, sizeof(ctx));
    return 64;
}

XUM_EXPORT int64_t xum_port_sha256_hex(const uint8_t *data, int64_t len, char *out_hex65) {
    if (!out_hex65 || len < 0) return -1;
    uint8_t st[128];
    xum_port_sha256_init(st);
    if (data && len > 0) {
        xum_port_sha256_update(st, data, len);
    }
    return xum_port_sha256_final_hex(st, out_hex65);
}

XUM_EXPORT int64_t xum_port_ssim_8x8_rows(const uint8_t *ref_y, const uint8_t *dist_y,
                                          int64_t w, int64_t r0, int64_t r1,
                                          uint8_t *row_res_stride16) {
    if (!ref_y || !dist_y || !row_res_stride16 || w < 8 || r1 <= r0 || r0 < 0) return 0;
    const size_t stride = (size_t)w;
    const int64_t bx_count = w / 8;
    const double c1 = 6.5025;
    const double c2 = 58.5225;

    for (int64_t by = r0; by < r1; by++) {
        const uint8_t *row_ref = ref_y + (size_t)(by * 8) * stride;
        const uint8_t *row_dist = dist_y + (size_t)(by * 8) * stride;
        int64_t row_sse = 0;
        double ssim_acc = 0.0;

        for (int64_t bx = 0; bx < bx_count; bx++) {
            const size_t x0 = (size_t)bx * 8u;
            uint32_t sum_a = 0, sum_b = 0, sum_aa = 0, sum_bb = 0, sum_ab = 0;
#if XUM_HAVE_NEON
            uint16x8_t va_sum = vdupq_n_u16(0);
            uint16x8_t vb_sum = vdupq_n_u16(0);
            uint32x4_t vaa0 = vdupq_n_u32(0), vaa1 = vdupq_n_u32(0);
            uint32x4_t vbb0 = vdupq_n_u32(0), vbb1 = vdupq_n_u32(0);
            uint32x4_t vab0 = vdupq_n_u32(0), vab1 = vdupq_n_u32(0);
            for (size_t r = 0; r < 8u; r++) {
                uint8x8_t a8 = vld1_u8(row_ref + r * stride + x0);
                uint8x8_t b8 = vld1_u8(row_dist + r * stride + x0);
                va_sum = vaddw_u8(va_sum, a8);
                vb_sum = vaddw_u8(vb_sum, b8);
                uint16x8_t aa16 = vmull_u8(a8, a8);
                uint16x8_t bb16 = vmull_u8(b8, b8);
                uint16x8_t ab16 = vmull_u8(a8, b8);
                vaa0 = vaddw_u16(vaa0, vget_low_u16(aa16));
                vaa1 = vaddw_u16(vaa1, vget_high_u16(aa16));
                vbb0 = vaddw_u16(vbb0, vget_low_u16(bb16));
                vbb1 = vaddw_u16(vbb1, vget_high_u16(bb16));
                vab0 = vaddw_u16(vab0, vget_low_u16(ab16));
                vab1 = vaddw_u16(vab1, vget_high_u16(ab16));
            }
            sum_a = vaddlvq_u16(va_sum);
            sum_b = vaddlvq_u16(vb_sum);
            sum_aa = vaddvq_u32(vaddq_u32(vaa0, vaa1));
            sum_bb = vaddvq_u32(vaddq_u32(vbb0, vbb1));
            sum_ab = vaddvq_u32(vaddq_u32(vab0, vab1));
#elif XUM_HAVE_SSE2
            const __m128i zero = _mm_setzero_si128();
            __m128i vsa = zero, vsb = zero, vsaa = zero, vsbb = zero, vsab = zero;
            for (size_t r = 0; r < 8u; r++) {
                __m128i a8 = _mm_loadl_epi64((const __m128i *)(row_ref + r * stride + x0));
                __m128i b8 = _mm_loadl_epi64((const __m128i *)(row_dist + r * stride + x0));
                vsa = _mm_add_epi64(vsa, _mm_sad_epu8(a8, zero));
                vsb = _mm_add_epi64(vsb, _mm_sad_epu8(b8, zero));
                __m128i a16 = _mm_unpacklo_epi8(a8, zero);
                __m128i b16 = _mm_unpacklo_epi8(b8, zero);
                vsaa = _mm_add_epi32(vsaa, _mm_madd_epi16(a16, a16));
                vsbb = _mm_add_epi32(vsbb, _mm_madd_epi16(b16, b16));
                vsab = _mm_add_epi32(vsab, _mm_madd_epi16(a16, b16));
            }
            sum_a = (uint32_t)_mm_cvtsi128_si32(vsa);
            sum_b = (uint32_t)_mm_cvtsi128_si32(vsb);
            uint32_t taa[4], tbb[4], tab[4];
            _mm_storeu_si128((__m128i *)taa, vsaa);
            _mm_storeu_si128((__m128i *)tbb, vsbb);
            _mm_storeu_si128((__m128i *)tab, vsab);
            sum_aa = taa[0] + taa[1] + taa[2] + taa[3];
            sum_bb = tbb[0] + tbb[1] + tbb[2] + tbb[3];
            sum_ab = tab[0] + tab[1] + tab[2] + tab[3];
#else
            for (size_t r = 0; r < 8u; r++) {
                const uint8_t *ra = row_ref + r * stride + x0;
                const uint8_t *rb = row_dist + r * stride + x0;
                for (size_t c = 0; c < 8u; c++) {
                    uint32_t a = (uint32_t)ra[c];
                    uint32_t b = (uint32_t)rb[c];
                    sum_a += a;
                    sum_b += b;
                    sum_aa += a * a;
                    sum_bb += b * b;
                    sum_ab += a * b;
                }
            }
#endif
            row_sse += (int64_t)sum_aa + (int64_t)sum_bb - 2LL * (int64_t)sum_ab;
            double sa = (double)sum_a;
            double sb = (double)sum_b;
            double ma = sa * (1.0 / 64.0);
            double mb = sb * (1.0 / 64.0);
            double va = ((double)sum_aa - sa * ma) / 63.0;
            double vb = ((double)sum_bb - sb * mb) / 63.0;
            double vab = ((double)sum_ab - sa * mb) / 63.0;
            double num = (2.0 * ma * mb + c1) * (2.0 * vab + c2);
            double den = (ma * ma + mb * mb + c1) * (va + vb + c2);
            ssim_acc += (den > 0.0) ? (num / den) : 1.0;
        }

        memcpy(row_res_stride16 + (size_t)by * 16u, &row_sse, sizeof(int64_t));
        memcpy(row_res_stride16 + (size_t)by * 16u + 8u, &ssim_acc, sizeof(double));
    }

    return (r1 - r0) * bx_count;
}

// ===================== Portable GIF89a Fast Palette + Quantize + Delta + LZW =====================

typedef struct {
    int32_t start;
    int32_t len;
    int64_t total_cnt;
    int32_t r0, r1, g0, g1, b0, b1;
} XumGifBox;

static void xum_gif_box_recompute(XumGifBox *bx, const uint16_t *order,
                                  const uint8_t *ur, const uint8_t *ug, const uint8_t *ub,
                                  const uint32_t *uc) {
    int32_t r0 = 255, r1 = 0, g0 = 255, g1 = 0, b0 = 255, b1 = 0;
    int64_t tot = 0;
    for (int32_t i = 0; i < bx->len; i++) {
        uint16_t id = order[bx->start + i];
        int32_t r = (int32_t)ur[id];
        int32_t g = (int32_t)ug[id];
        int32_t b = (int32_t)ub[id];
        if (r < r0) r0 = r;
        if (r > r1) r1 = r;
        if (g < g0) g0 = g;
        if (g > g1) g1 = g;
        if (b < b0) b0 = b;
        if (b > b1) b1 = b;
        tot += (int64_t)uc[id];
    }
    bx->total_cnt = tot;
    bx->r0 = r0; bx->r1 = r1;
    bx->g0 = g0; bx->g1 = g1;
    bx->b0 = b0; bx->b1 = b1;
}

static int64_t xum_gif_build_palette(const uint8_t *const *frames,
                                     int64_t n_frames, int64_t w, int64_t h,
                                     uint8_t *out_pal768) {
    if (!frames || n_frames <= 0 || w <= 0 || h <= 0 || !out_pal768) return 0;
    memset(out_pal768, 0, 768);

    uint32_t *hist = (uint32_t *)calloc(32768u, sizeof(uint32_t));
    uint64_t *rgb_sums = (uint64_t *)calloc(32768u * 3u, sizeof(uint64_t));
    uint8_t *ur = (uint8_t *)malloc(32768u);
    uint8_t *ug = (uint8_t *)malloc(32768u);
    uint8_t *ub = (uint8_t *)malloc(32768u);
    uint32_t *uc = (uint32_t *)malloc(32768u * sizeof(uint32_t));
    uint16_t *order = (uint16_t *)malloc(32768u * sizeof(uint16_t));
    uint16_t *tmp = (uint16_t *)malloc(32768u * sizeof(uint16_t));
    XumGifBox *boxes = (XumGifBox *)calloc(256u, sizeof(XumGifBox));
    if (!hist || !rgb_sums || !ur || !ug || !ub || !uc || !order || !tmp || !boxes) {
        free(hist); free(rgb_sums); free(ur); free(ug); free(ub); free(uc); free(order); free(tmp); free(boxes);
        return 0;
    }

    int64_t px_count = w * h;
    int64_t step = 1;
    if (n_frames * px_count > 1200000LL) step = 2;
    if (n_frames * px_count > 4000000LL) step = 4;

    for (int64_t fi = 0; fi < n_frames; fi++) {
        const uint8_t *fr = frames[fi];
        if (!fr) continue;
        for (int64_t pi = 0; pi < px_count; pi += step) {
            const uint8_t *p = fr + (size_t)pi * 3u;
            uint32_t k = (((uint32_t)p[0] >> 3) << 10) | (((uint32_t)p[1] >> 3) << 5) | ((uint32_t)p[2] >> 3);
            hist[k]++;
            size_t so = (size_t)k * 3u;
            rgb_sums[so + 0u] += (uint64_t)p[0];
            rgb_sums[so + 1u] += (uint64_t)p[1];
            rgb_sums[so + 2u] += (uint64_t)p[2];
        }
    }

    int32_t n_unique = 0;
    for (uint32_t k = 0; k < 32768u; k++) {
        uint32_t cnt = hist[k];
        if (cnt > 0u) {
            size_t so = (size_t)k * 3u;
            uint64_t half_c = (uint64_t)cnt >> 1;
            ur[n_unique] = (uint8_t)((rgb_sums[so + 0u] + half_c) / (uint64_t)cnt);
            ug[n_unique] = (uint8_t)((rgb_sums[so + 1u] + half_c) / (uint64_t)cnt);
            ub[n_unique] = (uint8_t)((rgb_sums[so + 2u] + half_c) / (uint64_t)cnt);
            uc[n_unique] = cnt;
            order[n_unique] = (uint16_t)n_unique;
            n_unique++;
        }
    }

    if (n_unique == 0) {
        free(hist); free(rgb_sums); free(ur); free(ug); free(ub); free(uc); free(order); free(tmp); free(boxes);
        return 1;
    }

    int32_t n_boxes = 1;
    boxes[0].start = 0;
    boxes[0].len = n_unique;
    xum_gif_box_recompute(&boxes[0], order, ur, ug, ub, uc);

    while (n_boxes < 255) {
        int32_t best_bi = -1;
        int64_t best_score = -1;
        for (int32_t bi = 0; bi < n_boxes; bi++) {
            const XumGifBox *bx = &boxes[bi];
            if (bx->len < 2) continue;
            int32_t sr = bx->r1 - bx->r0;
            int32_t sg = bx->g1 - bx->g0;
            int32_t sb = bx->b1 - bx->b0;
            int32_t sp = sr;
            if (sg > sp) sp = sg;
            if (sb > sp) sp = sb;
            if (sp <= 0) continue;
            int64_t score = (int64_t)sp * (bx->total_cnt + 16LL);
            if (score > best_score) {
                best_score = score;
                best_bi = bi;
            }
        }
        if (best_bi < 0) break;

        XumGifBox *bx = &boxes[best_bi];
        int32_t sr = bx->r1 - bx->r0;
        int32_t sg = bx->g1 - bx->g0;
        int32_t sb = bx->b1 - bx->b0;
        const uint8_t *ch = ur;
        if (sg >= sr && sg >= sb) ch = ug;
        else if (sb >= sr && sb >= sg) ch = ub;

        int64_t bin_cnt[32];
        memset(bin_cnt, 0, sizeof(bin_cnt));
        for (int32_t j = 0; j < bx->len; j++) {
            uint16_t id = order[bx->start + j];
            bin_cnt[(ch[id] >> 3) & 31] += (int64_t)uc[id];
        }
        int64_t half = bx->total_cnt / 2;
        int64_t acc = 0;
        int32_t split_bin = 0;
        for (int32_t b = 0; b < 32; b++) {
            acc += bin_cnt[b];
            if (acc >= half) {
                split_bin = b;
                break;
            }
        }

        int32_t l_cnt = 0;
        int32_t r_cnt = 0;
        for (int32_t j = 0; j < bx->len; j++) {
            uint16_t id = order[bx->start + j];
            if (((int32_t)(ch[id] >> 3) & 31) <= split_bin) {
                tmp[l_cnt++] = id;
            } else {
                tmp[bx->len - 1 - r_cnt] = id;
                r_cnt++;
            }
        }
        if (l_cnt == 0 || r_cnt == 0) {
            l_cnt = bx->len / 2;
            r_cnt = bx->len - l_cnt;
        } else {
            memcpy(order + bx->start, tmp, (size_t)bx->len * sizeof(uint16_t));
        }

        int32_t r_start = bx->start + l_cnt;
        bx->len = l_cnt;
        xum_gif_box_recompute(bx, order, ur, ug, ub, uc);

        XumGifBox *rbx = &boxes[n_boxes++];
        rbx->start = r_start;
        rbx->len = r_cnt;
        xum_gif_box_recompute(rbx, order, ur, ug, ub, uc);
    }

    for (int32_t bi = 0; bi < n_boxes; bi++) {
        const XumGifBox *bx = &boxes[bi];
        int64_t rs = 0, gs = 0, bs = 0, wt = 0;
        for (int32_t j = 0; j < bx->len; j++) {
            uint16_t id = order[bx->start + j];
            int64_t w0 = (int64_t)uc[id];
            rs += (int64_t)ur[id] * w0;
            gs += (int64_t)ug[id] * w0;
            bs += (int64_t)ub[id] * w0;
            wt += w0;
        }
        if (wt <= 0) wt = 1;
        int64_t rv = rs / wt; if (rv < 0) rv = 0; if (rv > 255) rv = 255;
        int64_t gv = gs / wt; if (gv < 0) gv = 0; if (gv > 255) gv = 255;
        int64_t bv = bs / wt; if (bv < 0) bv = 0; if (bv > 255) bv = 255;
        out_pal768[(size_t)bi * 3u + 0u] = (uint8_t)rv;
        out_pal768[(size_t)bi * 3u + 1u] = (uint8_t)gv;
        out_pal768[(size_t)bi * 3u + 2u] = (uint8_t)bv;
    }

    free(hist); free(rgb_sums); free(ur); free(ug); free(ub); free(uc); free(order); free(tmp); free(boxes);
    return (int64_t)n_boxes;
}

static inline int32_t xum_gif_nearest_pal(int32_t r, int32_t g, int32_t b,
                                          const uint8_t *pal768, int32_t n_colors) {
    int32_t best_i = 0;
    int32_t best_d = 2000000000;
    for (int32_t i = 0; i < n_colors; i++) {
        const uint8_t *p = pal768 + (size_t)i * 3u;
        int32_t dr = r - (int32_t)p[0];
        int32_t dg = g - (int32_t)p[1];
        int32_t db = b - (int32_t)p[2];
        int32_t d = dr * dr * 2 + dg * dg * 4 + db * db;
        if (d < best_d) {
            best_d = d;
            best_i = i;
            if (d == 0) return i;
        }
    }
    return best_i;
}

typedef struct {
    uint8_t *out;
    int64_t cap;
    int64_t pos;
    int64_t sub_len_pos;
    int32_t sub_cnt;
    uint32_t bit_buf;
    int32_t bit_cnt;
    int overflow;
} XumGifLzwOut;

static inline void xum_gif_lzw_byte(XumGifLzwOut *w, uint8_t b) {
    if (w->overflow) return;
    if (w->sub_cnt == 255) {
        w->out[w->sub_len_pos] = 255u;
        if (w->pos + 2 >= w->cap) { w->overflow = 1; return; }
        w->sub_len_pos = w->pos++;
        w->sub_cnt = 0;
    }
    if (w->pos >= w->cap) { w->overflow = 1; return; }
    w->out[w->pos++] = b;
    w->sub_cnt++;
}

static inline void xum_gif_lzw_code(XumGifLzwOut *w, uint32_t code, int32_t width) {
    w->bit_buf |= (code << w->bit_cnt);
    w->bit_cnt += width;
    while (w->bit_cnt >= 8) {
        xum_gif_lzw_byte(w, (uint8_t)(w->bit_buf & 0xFFu));
        w->bit_buf >>= 8;
        w->bit_cnt -= 8;
    }
}

// Multi-threaded end-to-end GIF89a encoder: parallel 32K LUT build -> parallel frame quantization
// -> parallel per-frame delta bbox + LZW compression -> single sequential file write.

typedef struct {
    const uint8_t *pal768;
    int32_t n_colors;
    uint8_t *lut32k;
} XumGifLutCtx;

static void gif_build_lut_range(int64_t s, int64_t e, void *vctx) {
    XumGifLutCtx *c = (XumGifLutCtx *)vctx;
    for (int64_t k = s; k < e; k++) {
        int32_t r = (int32_t)((((uint32_t)k >> 10) & 31u) << 3) | 4;
        int32_t g = (int32_t)((((uint32_t)k >> 5) & 31u) << 3) | 4;
        int32_t b = (int32_t)(((uint32_t)k & 31u) << 3) | 4;
        c->lut32k[k] = (uint8_t)xum_gif_nearest_pal(r, g, b, c->pal768, c->n_colors);
    }
}

typedef struct {
    const uint8_t *const *frames;
    int64_t w;
    int64_t h;
    int64_t dither;
    const uint8_t *pal768;
    const uint8_t *lut32k;
    uint8_t *idx_all;
} XumGifQuantCtx;

static void gif_quant_frames_range(int64_t s, int64_t e, void *vctx) {
    static const int32_t kBayer[16] = {
        -11,  1,  -8,  4,
          7, -5,  10, -2,
         -7,  5, -10,  2,
         11, -1,   8, -4
    };
    XumGifQuantCtx *c = (XumGifQuantCtx *)vctx;
    const size_t px_n = (size_t)c->w * (size_t)c->h;
    const uint8_t *pal = c->pal768;
    const uint8_t *lut = c->lut32k;

    for (int64_t fi = s; fi < e; fi++) {
        const uint8_t *rgb = c->frames[fi];
        uint8_t *dst = c->idx_all + (size_t)fi * px_n;
        if (!rgb) {
            memset(dst, 0, px_n);
            continue;
        }
        if (c->dither) {
            for (int64_t y = 0; y < c->h; y++) {
                const int32_t *brow = kBayer + ((y & 3) * 4);
                const uint8_t *srow = rgb + (size_t)y * (size_t)c->w * 3u;
                uint8_t *drow = dst + (size_t)y * (size_t)c->w;
                for (int64_t x = 0; x < c->w; x++) {
                    const uint8_t *px = srow + (size_t)x * 3u;
                    uint32_t k0 = (((uint32_t)px[0] >> 3) << 10) | (((uint32_t)px[1] >> 3) << 5) | ((uint32_t)px[2] >> 3);
                    uint8_t idx0 = lut[k0];
                    const uint8_t *mp = pal + (size_t)idx0 * 3u;
                    int32_t dr = (int32_t)px[0] - (int32_t)mp[0];
                    int32_t dg = (int32_t)px[1] - (int32_t)mp[1];
                    int32_t db = (int32_t)px[2] - (int32_t)mp[2];
                    // Skip ordered dithering on pixels already close to an exact palette entry
                    if (dr * dr * 2 + dg * dg * 4 + db * db <= 160) {
                        drow[x] = idx0;
                    } else {
                        int32_t d = brow[x & 3];
                        int32_t rv = (int32_t)px[0] + d; if (rv < 0) rv = 0; else if (rv > 255) rv = 255;
                        int32_t gv = (int32_t)px[1] + d; if (gv < 0) gv = 0; else if (gv > 255) gv = 255;
                        int32_t bv = (int32_t)px[2] + d; if (bv < 0) bv = 0; else if (bv > 255) bv = 255;
                        uint32_t k = (((uint32_t)rv >> 3) << 10) | (((uint32_t)gv >> 3) << 5) | ((uint32_t)bv >> 3);
                        drow[x] = lut[k];
                    }
                }
            }
        } else {
            for (size_t i = 0; i < px_n; i++) {
                const uint8_t *px = rgb + i * 3u;
                uint32_t k = (((uint32_t)px[0] >> 3) << 10) | (((uint32_t)px[1] >> 3) << 5) | ((uint32_t)px[2] >> 3);
                dst[i] = lut[k];
            }
        }
    }
}

typedef struct {
    const uint8_t *idx_all;
    int64_t w;
    int64_t h;
    int64_t delay_cs;
    uint8_t **chunks;
    int64_t *chunk_lens;
} XumGifLzwCtx;

static void gif_lzw_frames_range(int64_t s, int64_t e, void *vctx) {
    XumGifLzwCtx *c = (XumGifLzwCtx *)vctx;
    const int64_t w = c->w;
    const int64_t h = c->h;
    const size_t px_n = (size_t)w * (size_t)h;
    const int64_t max_chunk = (int64_t)px_n * 2LL + 4096LL;

    uint32_t *ht_kv = (uint32_t *)malloc(8192u * sizeof(uint32_t));
    uint16_t *ht_gen = (uint16_t *)calloc(8192u, sizeof(uint16_t));
    if (!ht_kv || !ht_gen) {
        free(ht_kv);
        free(ht_gen);
        return;
    }
    uint16_t cur_gen = 0u;

    for (int64_t fi = s; fi < e; fi++) {
        const uint8_t *cur = c->idx_all + (size_t)fi * px_n;
        const uint8_t *prev = (fi > 0) ? (c->idx_all + (size_t)(fi - 1) * px_n) : NULL;

        int64_t min_x = 0, min_y = 0, max_x = w - 1, max_y = h - 1;
        int64_t use_trans = 0;
        int identical = 0;

        if (prev) {
            int64_t fx0 = w, fy0 = h, fx1 = -1, fy1 = -1;
            for (int64_t y = 0; y < h; y++) {
                const uint8_t *crow = cur + (size_t)y * (size_t)w;
                const uint8_t *prow = prev + (size_t)y * (size_t)w;
                int64_t x = 0;
                // Skip identical 8-byte spans rapidly
                while (x + 8 <= w) {
                    uint64_t va, vb;
                    memcpy(&va, crow + x, 8);
                    memcpy(&vb, prow + x, 8);
                    if (va != vb) break;
                    x += 8;
                }
                if (x >= w) continue;
                while (x < w && crow[x] == prow[x]) x++;
                if (x >= w) continue;
                if (y < fy0) fy0 = y;
                fy1 = y;
                if (x < fx0) fx0 = x;
                int64_t rx = w - 1;
                while (rx > fx1 && crow[rx] == prow[rx]) rx--;
                if (rx > fx1) fx1 = rx;
            }
            use_trans = 1;
            if (fx1 < fx0) {
                min_x = 0; min_y = 0; max_x = 0; max_y = 0;
                identical = 1;
            } else {
                min_x = fx0; min_y = fy0; max_x = fx1; max_y = fy1;
            }
        }

        int64_t bw = max_x - min_x + 1;
        int64_t bh = max_y - min_y + 1;
        int64_t cap = bw * bh * 2LL + 4096LL;
        if (cap > max_chunk) cap = max_chunk;
        uint8_t *buf = (uint8_t *)malloc((size_t)cap);
        if (!buf) {
            c->chunks[fi] = NULL;
            c->chunk_lens[fi] = -1;
            continue;
        }

        // 8-byte GCE + 10-byte Image Descriptor
        int64_t f_delay = c->delay_cs;
        if (f_delay < 0) {
            double fps = (double)(-f_delay) / 1000.0;
            if (fps < 0.1) fps = 0.1;
            int64_t t0_cs = (int64_t)((double)fi * 100.0 / fps + 0.5);
            int64_t t1_cs = (int64_t)((double)(fi + 1) * 100.0 / fps + 0.5);
            f_delay = t1_cs - t0_cs;
            if (f_delay < 2) f_delay = 2;
        }
        buf[0] = 0x21u; buf[1] = 0xF9u; buf[2] = 4u;
        buf[3] = use_trans ? 0x05u : 0x04u;
        buf[4] = (uint8_t)(f_delay & 255);
        buf[5] = (uint8_t)((f_delay >> 8) & 255);
        buf[6] = 255u; buf[7] = 0u;
        buf[8] = 0x2Cu;
        buf[9]  = (uint8_t)(min_x & 255); buf[10] = (uint8_t)((min_x >> 8) & 255);
        buf[11] = (uint8_t)(min_y & 255); buf[12] = (uint8_t)((min_y >> 8) & 255);
        buf[13] = (uint8_t)(bw & 255);    buf[14] = (uint8_t)((bw >> 8) & 255);
        buf[15] = (uint8_t)(bh & 255);    buf[16] = (uint8_t)((bh >> 8) & 255);
        buf[17] = 0u;

        XumGifLzwOut lw;
        lw.out = buf + 18;
        lw.cap = cap - 18;
        lw.pos = 0;
        lw.bit_buf = 0;
        lw.bit_cnt = 0;
        lw.overflow = 0;

        lw.out[lw.pos++] = 8u;
        lw.sub_len_pos = lw.pos++;
        lw.sub_cnt = 0;

        xum_gif_lzw_code(&lw, 256u, 9);
        if (identical) {
            xum_gif_lzw_code(&lw, 255u, 9);
            xum_gif_lzw_code(&lw, 257u, 9);
        } else {
            if (cur_gen == 65535u) {
                memset(ht_gen, 0, 8192u * sizeof(uint16_t));
                cur_gen = 1u;
            } else {
                cur_gen++;
            }
            uint32_t next_code = 258u;
            int32_t code_bits = 9;
            uint32_t code_limit = 512u;
            const uint32_t mask = 8191u;
            int have_prefix = 0;
            uint32_t prefix = 0u;

            for (int64_t y = min_y; y <= max_y; y++) {
                const uint8_t *crow = cur + (size_t)y * (size_t)w;
                const uint8_t *prow = use_trans ? (prev + (size_t)y * (size_t)w) : NULL;
                for (int64_t x = min_x; x <= max_x; x++) {
                    uint32_t sym = (uint32_t)crow[x];
                    if (prow && sym == (uint32_t)prow[x]) sym = 255u;
                    if (!have_prefix) {
                        prefix = sym;
                        have_prefix = 1;
                        continue;
                    }
                    uint32_t key = (prefix << 8) | sym;
                    uint32_t slot = ((key * 2654435761u) >> 19) & mask;
                    int32_t found = -1;
                    while (ht_gen[slot] == cur_gen) {
                        uint32_t kv = ht_kv[slot];
                        if ((kv >> 12) == key) {
                            found = (int32_t)(kv & 0xFFFu);
                            break;
                        }
                        slot = (slot + 1u) & mask;
                    }
                    if (found >= 0) {
                        prefix = (uint32_t)found;
                    } else {
                        xum_gif_lzw_code(&lw, prefix, code_bits);
                        if (next_code < 4096u) {
                            ht_kv[slot] = (key << 12) | next_code;
                            ht_gen[slot] = cur_gen;
                            if (next_code == code_limit && code_bits < 12) {
                                code_bits++;
                                code_limit <<= 1;
                            }
                            next_code++;
                        } else {
                            xum_gif_lzw_code(&lw, 256u, code_bits);
                            if (cur_gen == 65535u) {
                                memset(ht_gen, 0, 8192u * sizeof(uint16_t));
                                cur_gen = 1u;
                            } else {
                                cur_gen++;
                            }
                            next_code = 258u;
                            code_bits = 9;
                            code_limit = 512u;
                        }
                        prefix = sym;
                    }
                }
            }
            if (have_prefix) xum_gif_lzw_code(&lw, prefix, code_bits);
            xum_gif_lzw_code(&lw, 257u, code_bits);
        }

        if (lw.bit_cnt > 0) {
            xum_gif_lzw_byte(&lw, (uint8_t)(lw.bit_buf & 0xFFu));
        }
        if (lw.overflow || lw.pos >= lw.cap) {
            free(buf);
            c->chunks[fi] = NULL;
            c->chunk_lens[fi] = -1;
            continue;
        }
        if (lw.sub_cnt > 0) {
            lw.out[lw.sub_len_pos] = (uint8_t)lw.sub_cnt;
        } else {
            lw.pos = lw.sub_len_pos;
        }
        if (lw.pos >= lw.cap) {
            free(buf);
            c->chunks[fi] = NULL;
            c->chunk_lens[fi] = -1;
            continue;
        }
        lw.out[lw.pos++] = 0u;
        c->chunks[fi] = buf;
        c->chunk_lens[fi] = 18LL + lw.pos;
    }

    free(ht_kv);
    free(ht_gen);
}

XUM_EXPORT int64_t xum_port_gif_save_frames_mt(const char *out_path,
                                               const uint8_t *const *frames,
                                               int64_t n_frames, int64_t w, int64_t h,
                                               int64_t delay_cs, int64_t dither,
                                               int64_t *out_pal_colors) {
    if (!out_path || !frames || n_frames <= 0 || w <= 0 || h <= 0) return -1;
    uint8_t pal768[768];
    int64_t nc = xum_gif_build_palette(frames, n_frames, w, h, pal768);
    if (nc <= 0) return -2;
    if (out_pal_colors) *out_pal_colors = nc;

    uint8_t *lut32k = (uint8_t *)malloc(32768u);
    uint8_t *idx_all = (uint8_t *)malloc((size_t)n_frames * (size_t)w * (size_t)h);
    uint8_t **chunks = (uint8_t **)calloc((size_t)n_frames, sizeof(uint8_t *));
    int64_t *chunk_lens = (int64_t *)calloc((size_t)n_frames, sizeof(int64_t));
    if (!lut32k || !idx_all || !chunks || !chunk_lens) {
        free(lut32k); free(idx_all); free(chunks); free(chunk_lens);
        return -3;
    }

    XumGifLutCtx lctx = { pal768, (int32_t)nc, lut32k };
    xum_port_parallel_for(32768, 512, gif_build_lut_range, &lctx);

    XumGifQuantCtx qctx = { frames, w, h, dither, pal768, lut32k, idx_all };
    xum_port_parallel_for(n_frames, 2, gif_quant_frames_range, &qctx);

    XumGifLzwCtx zctx = { idx_all, w, h, delay_cs, chunks, chunk_lens };
    xum_port_parallel_for(n_frames, 2, gif_lzw_frames_range, &zctx);

    int64_t total_written = -1;
    FILE *fp = xum_fopen(out_path, "wb");
    if (fp) {
        uint8_t hdr[13 + 768 + 19];
        hdr[0] = 'G'; hdr[1] = 'I'; hdr[2] = 'F'; hdr[3] = '8'; hdr[4] = '9'; hdr[5] = 'a';
        hdr[6] = (uint8_t)(w & 255); hdr[7] = (uint8_t)((w >> 8) & 255);
        hdr[8] = (uint8_t)(h & 255); hdr[9] = (uint8_t)((h >> 8) & 255);
        hdr[10] = 0xF7u; hdr[11] = 0u; hdr[12] = 0u;
        memcpy(hdr + 13, pal768, 768);
        static const uint8_t kNetscape[19] = {
            0x21u, 0xFFu, 11u, 'N','E','T','S','C','A','P','E','2','.','0',
            3u, 1u, 0u, 0u, 0u
        };
        memcpy(hdr + 13 + 768, kNetscape, 19);

        int ok = (fwrite(hdr, 1, sizeof(hdr), fp) == sizeof(hdr));
        int64_t tot = (int64_t)sizeof(hdr);
        for (int64_t fi = 0; fi < n_frames && ok; fi++) {
            if (!chunks[fi] || chunk_lens[fi] <= 0) {
                ok = 0;
                break;
            }
            if (fwrite(chunks[fi], 1, (size_t)chunk_lens[fi], fp) != (size_t)chunk_lens[fi]) {
                ok = 0;
                break;
            }
            tot += chunk_lens[fi];
        }
        uint8_t trailer = 0x3Bu;
        if (ok && fwrite(&trailer, 1, 1, fp) == 1) {
            tot += 1;
            total_written = tot;
        }
        if (fclose(fp) != 0) total_written = -4;
    }

    for (int64_t fi = 0; fi < n_frames; fi++) free(chunks[fi]);
    free(chunk_lens);
    free(chunks);
    free(idx_all);
    free(lut32k);
    return total_written;
}
