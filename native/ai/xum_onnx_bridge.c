// Cross-Platform ONNX Runtime Dynamic AI Bridge for xum (macOS + Linux + Windows).
// Zero hard-linked external libraries and zero external ONNX Runtime headers:
//   - Dynamically probes libonnxruntime / onnxruntime.dll via xum_dl_open
//   - Reports detected Execution Providers (CUDA, TensorRT, ROCm, DirectML, CoreML, CPU)
//   - Parses ONNX ModelProto protobuf metadata directly in C11 (works even without libonnxruntime!)

#if !defined(_WIN32) && !defined(__APPLE__)
  #ifndef _POSIX_C_SOURCE
    #define _POSIX_C_SOURCE 200809L
  #endif
#endif

#include "../portable/xum_platform.h"
#include "xum_onnx_abi.h"

#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#ifndef _WIN32
  #include <dirent.h>
  #include <time.h>
#endif

// ===================== Minimal ABI-Stable ONNX Runtime C API =====================

#if defined(_WIN32) && !defined(_WIN64)
  #define XUM_ORT_API_CALL __stdcall
#else
  #define XUM_ORT_API_CALL
#endif

typedef struct XumOrtApiBase {
    const void *(XUM_ORT_API_CALL *GetApi)(uint32_t version);
    const char *(XUM_ORT_API_CALL *GetVersionString)(void);
} XumOrtApiBase;

typedef const XumOrtApiBase *(XUM_ORT_API_CALL *fn_OrtGetApiBase)(void);

#define XUM_ORT_FN(vt, idx, fn_var) \
    do { \
        void *xum_p_ = (void *)(uintptr_t)(vt)[(idx)]; \
        memcpy(&(fn_var), &xum_p_, sizeof(fn_var)); \
    } while (0)

#define XUM_DL_FN(lib, sym_name, fn_var) \
    do { \
        void *xum_p_ = xum_dl_sym((lib), (sym_name)); \
        memcpy(&(fn_var), &xum_p_, sizeof(fn_var)); \
    } while (0)

typedef const char *(XUM_ORT_API_CALL *fn_OrtGetErrorMessage)(const void *status);
typedef void *(XUM_ORT_API_CALL *fn_OrtCreateEnv)(int log_level, const char *logid, void **out_env);
typedef void *(XUM_ORT_API_CALL *fn_OrtCreateSessionFromArray)(const void *env, const void *model_data, size_t model_data_length, const void *options, void **out_sess);
typedef void *(XUM_ORT_API_CALL *fn_OrtRun)(void *sess, const void *run_opts, const char *const *in_names, const void *const *in_vals, size_t in_len, const char *const *out_names, size_t out_len, void **out_vals);
typedef void *(XUM_ORT_API_CALL *fn_OrtCreateSessionOptions)(void **out_opts);
typedef void *(XUM_ORT_API_CALL *fn_OrtSetSessionGraphOptimizationLevel)(void *opts, int level);
typedef void *(XUM_ORT_API_CALL *fn_OrtSetIntraOpNumThreads)(void *opts, int threads);
typedef void *(XUM_ORT_API_CALL *fn_OrtSessionGetCount)(const void *sess, size_t *out);
typedef void *(XUM_ORT_API_CALL *fn_OrtSessionGetTypeInfo)(const void *sess, size_t idx, void **out_info);
typedef void *(XUM_ORT_API_CALL *fn_OrtSessionGetName)(const void *sess, size_t idx, void *alloc, char **out_name);
typedef void *(XUM_ORT_API_CALL *fn_OrtCreateTensorWithDataAsOrtValue)(const void *mem_info, void *data, size_t data_len, const int64_t *shape, size_t shape_len, int elem_type, void **out_val);
typedef void *(XUM_ORT_API_CALL *fn_OrtGetTensorMutableData)(void *val, void **out_ptr);
typedef void *(XUM_ORT_API_CALL *fn_OrtCastTypeInfoToTensorInfo)(const void *type_info, const void **out_tensor_info);
typedef void *(XUM_ORT_API_CALL *fn_OrtGetTensorElementType)(const void *tensor_info, int *out_type);
typedef void *(XUM_ORT_API_CALL *fn_OrtGetDimensionsCount)(const void *tensor_info, size_t *out_dims);
typedef void *(XUM_ORT_API_CALL *fn_OrtGetDimensions)(const void *tensor_info, int64_t *dim_values, size_t len);
typedef void *(XUM_ORT_API_CALL *fn_OrtGetTensorTypeAndShape)(const void *val, void **out_info);
typedef void *(XUM_ORT_API_CALL *fn_OrtCreateCpuMemoryInfo)(int alloc_type, int mem_type, void **out);
typedef void *(XUM_ORT_API_CALL *fn_OrtAllocatorFree)(void *alloc, void *p);
typedef void *(XUM_ORT_API_CALL *fn_OrtGetAllocatorWithDefaultOptions)(void **out_alloc);
typedef void (XUM_ORT_API_CALL *fn_OrtReleasePtr)(void *);
typedef void *(XUM_ORT_API_CALL *fn_OrtAppendCoreML)(void *opts, uint32_t flags);

typedef struct {
    fn_OrtGetErrorMessage                  GetErrorMessage;
    fn_OrtCreateEnv                        CreateEnv;
    fn_OrtCreateSessionFromArray           CreateSessionFromArray;
    fn_OrtRun                              Run;
    fn_OrtCreateSessionOptions             CreateSessionOptions;
    fn_OrtSetSessionGraphOptimizationLevel SetSessionGraphOptimizationLevel;
    fn_OrtSetIntraOpNumThreads             SetIntraOpNumThreads;
    fn_OrtSessionGetCount                  SessionGetInputCount;
    fn_OrtSessionGetCount                  SessionGetOutputCount;
    fn_OrtSessionGetTypeInfo               SessionGetInputTypeInfo;
    fn_OrtSessionGetTypeInfo               SessionGetOutputTypeInfo;
    fn_OrtSessionGetName                   SessionGetInputName;
    fn_OrtSessionGetName                   SessionGetOutputName;
    fn_OrtCreateTensorWithDataAsOrtValue   CreateTensorWithDataAsOrtValue;
    fn_OrtGetTensorMutableData             GetTensorMutableData;
    fn_OrtCastTypeInfoToTensorInfo         CastTypeInfoToTensorInfo;
    fn_OrtGetTensorElementType             GetTensorElementType;
    fn_OrtGetDimensionsCount               GetDimensionsCount;
    fn_OrtGetDimensions                    GetDimensions;
    fn_OrtGetTensorTypeAndShape            GetTensorTypeAndShape;
    fn_OrtCreateCpuMemoryInfo              CreateCpuMemoryInfo;
    fn_OrtAllocatorFree                    AllocatorFree;
    fn_OrtGetAllocatorWithDefaultOptions   GetAllocatorWithDefaultOptions;
    fn_OrtReleasePtr                       ReleaseEnv;
    fn_OrtReleasePtr                       ReleaseStatus;
    fn_OrtReleasePtr                       ReleaseMemoryInfo;
    fn_OrtReleasePtr                       ReleaseSession;
    fn_OrtReleasePtr                       ReleaseValue;
    fn_OrtReleasePtr                       ReleaseTypeInfo;
    fn_OrtReleasePtr                       ReleaseTensorTypeAndShapeInfo;
    fn_OrtReleasePtr                       ReleaseSessionOptions;
} XumOrtVtable;

// ===================== Thread-Safe Runtime Discovery =====================

typedef struct {
    int      available;
    xum_dl_t lib;
    const XumOrtApiBase *api_base;
    char     version[64];
    char     lib_path[512];
    int      has_cuda;
    int      has_tensorrt;
    int      has_rocm;
    int      has_directml;
    int      has_coreml;
} XumOnnxState;

static XumOnnxState g_ort;
static xum_once_t g_ort_once = XUM_ONCE_INIT;

static int try_load_ort_path(const char *path) {
    if (!path || !path[0]) return 0;
    xum_dl_t h = xum_dl_open(path);
    if (!h) return 0;

    fn_OrtGetApiBase get_base = NULL;
    XUM_DL_FN(h, "OrtGetApiBase", get_base);
    if (!get_base) {
        xum_dl_close(h);
        return 0;
    }

    const XumOrtApiBase *base = get_base();
    if (!base || !base->GetVersionString) {
        xum_dl_close(h);
        return 0;
    }

    const char *ver = base->GetVersionString();
    if (!ver || !ver[0]) {
        xum_dl_close(h);
        return 0;
    }

    g_ort.lib = h;
    g_ort.api_base = base;
    g_ort.available = 1;
    snprintf(g_ort.version, sizeof(g_ort.version), "%s", ver);
    snprintf(g_ort.lib_path, sizeof(g_ort.lib_path), "%s", path);
    return 1;
}

static int probe_optional_lib(const char *const *cands) {
    xum_dl_t h = xum_dl_open_candidates(cands);
    if (h) {
        xum_dl_close(h);
        return 1;
    }
    return 0;
}

static void load_onnx_once(void) {
    const char *env_path = getenv("XUM_ONNXRUNTIME_LIB");
    int loaded = 0;
    if (env_path && env_path[0]) {
        loaded = try_load_ort_path(env_path);
    }

    if (!loaded) {
        static const char *const kOrtCands[] = {
        #if XUM_OS_WINDOWS
            "onnxruntime.dll",
            "libonnxruntime.dll",
        #elif defined(__APPLE__)
            "/opt/homebrew/lib/libonnxruntime.dylib",
            "/usr/local/lib/libonnxruntime.dylib",
            "libonnxruntime.dylib",
        #else
            "libonnxruntime.so.1",
            "libonnxruntime.so",
            "/usr/local/lib/libonnxruntime.so",
            "/usr/lib/libonnxruntime.so",
            "/usr/lib/x86_64-linux-gnu/libonnxruntime.so",
            "/usr/lib/aarch64-linux-gnu/libonnxruntime.so",
        #endif
            NULL
        };
        for (int i = 0; kOrtCands[i] != NULL; i++) {
            if (try_load_ort_path(kOrtCands[i])) {
                loaded = 1;
                break;
            }
        }
    }

#ifndef _WIN32
    if (!loaded) {
        static const char *const kScanDirs[] = {
            "/opt/anaconda3/lib/python3.12/site-packages/onnxruntime/capi",
            "/opt/miniconda3/lib/python3.12/site-packages/onnxruntime/capi",
            "/opt/homebrew/lib",
            "/usr/local/lib",
            NULL
        };
        for (int d = 0; kScanDirs[d] != NULL && !loaded; d++) {
            DIR *dp = opendir(kScanDirs[d]);
            if (!dp) continue;
            struct dirent *ent;
            while ((ent = readdir(dp)) != NULL) {
                const char *nm = ent->d_name;
                int match = 0;
#if defined(__APPLE__)
                size_t nlen = strlen(nm);
                if (nlen > 6 &&
                    strncmp(nm, "libonnxruntime", 14) == 0 &&
                    strcmp(nm + nlen - 6, ".dylib") == 0 &&
                    strstr(nm, "providers") == NULL) {
                    match = 1;
                }
#else
                if (strncmp(nm, "libonnxruntime.so", 17) == 0 &&
                    strstr(nm, "providers") == NULL) {
                    match = 1;
                }
#endif
                if (!match) continue;
                char cand[1024];
                int nw = snprintf(cand, sizeof(cand), "%s/%s", kScanDirs[d], nm);
                if (nw > 0 && (size_t)nw < sizeof(cand)) {
                    if (try_load_ort_path(cand)) {
                        loaded = 1;
                        break;
                    }
                }
            }
            closedir(dp);
        }
    }
#endif

    if (!loaded) {
        snprintf(g_ort.version, sizeof(g_ort.version), "not-installed");
        g_ort.lib_path[0] = '\0';
    }

    // Probe optional Execution Provider shared libraries (and symbols if libonnxruntime loaded)
    {
        static const char *const kCudaEp[] = {
        #if XUM_OS_WINDOWS
            "onnxruntime_providers_cuda.dll",
        #elif defined(__APPLE__)
            "/opt/homebrew/lib/libonnxruntime_providers_cuda.dylib",
            "libonnxruntime_providers_cuda.dylib",
        #else
            "libonnxruntime_providers_cuda.so",
        #endif
            NULL
        };
        g_ort.has_cuda = probe_optional_lib(kCudaEp) ||
                         (g_ort.lib && xum_dl_sym(g_ort.lib, "OrtSessionOptionsAppendExecutionProvider_CUDA") != NULL);
    }

    {
        static const char *const kTrtEp[] = {
        #if XUM_OS_WINDOWS
            "onnxruntime_providers_tensorrt.dll",
        #elif defined(__APPLE__)
            "/opt/homebrew/lib/libonnxruntime_providers_tensorrt.dylib",
            "libonnxruntime_providers_tensorrt.dylib",
        #else
            "libonnxruntime_providers_tensorrt.so",
        #endif
            NULL
        };
        g_ort.has_tensorrt = probe_optional_lib(kTrtEp) ||
                             (g_ort.lib && xum_dl_sym(g_ort.lib, "OrtSessionOptionsAppendExecutionProvider_Tensorrt") != NULL);
    }

    {
        static const char *const kRocmEp[] = {
        #if XUM_OS_WINDOWS
            "onnxruntime_providers_rocm.dll",
        #elif defined(__APPLE__)
            "/opt/homebrew/lib/libonnxruntime_providers_rocm.dylib",
            "libonnxruntime_providers_rocm.dylib",
        #else
            "libonnxruntime_providers_rocm.so",
        #endif
            NULL
        };
        g_ort.has_rocm = probe_optional_lib(kRocmEp) ||
                         (g_ort.lib && xum_dl_sym(g_ort.lib, "OrtSessionOptionsAppendExecutionProvider_ROCM") != NULL);
    }

#if XUM_OS_WINDOWS
    {
        static const char *const kDmlEp[] = {
            "DirectML.dll",
            NULL
        };
        g_ort.has_directml = probe_optional_lib(kDmlEp) ||
                             (g_ort.lib && xum_dl_sym(g_ort.lib, "OrtSessionOptionsAppendExecutionProvider_DML") != NULL);
    }
#endif

#if defined(__APPLE__)
    g_ort.has_coreml = 1;
#endif
}

// ===================== JSON Escaping Helper =====================

static size_t onnx_json_escape(const char *src, char *dst, size_t cap) {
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

// ===================== Streaming 64-bit ONNX Protobuf Reader =====================

static int xum_fseek64(FILE *fp, int64_t offset, int origin) {
#if XUM_OS_WINDOWS
    return _fseeki64(fp, offset, origin);
#else
    return fseeko(fp, (off_t)offset, origin);
#endif
}

static int64_t xum_ftell64(FILE *fp) {
#if XUM_OS_WINDOWS
    return (int64_t)_ftelli64(fp);
#else
    return (int64_t)ftello(fp);
#endif
}

typedef struct {
    FILE   *fp;
    int64_t pos;
    int64_t file_size;
} OnnxPbStream;

static int pb_read_varint(OnnxPbStream *s, int64_t limit_end, uint64_t *out_val) {
    uint64_t result = 0;
    int shift = 0;
    for (int i = 0; i < 10; i++) {
        if (s->pos >= limit_end) return 0;
        int ch = fgetc(s->fp);
        if (ch == EOF) return 0;
        s->pos++;
        uint8_t b = (uint8_t)ch;
        if (i == 9 && (b & 0xFEu) != 0) return 0; // overflow uint64
        result |= ((uint64_t)(b & 0x7Fu)) << shift;
        if ((b & 0x80u) == 0) {
            *out_val = result;
            return 1;
        }
        shift += 7;
    }
    return 0;
}

static int pb_skip_bytes(OnnxPbStream *s, int64_t limit_end, int64_t count) {
    if (count < 0 || count > (limit_end - s->pos)) return 0;
    if (count == 0) return 1;
    if (xum_fseek64(s->fp, count, SEEK_CUR) != 0) return 0;
    s->pos += count;
    return 1;
}

static int pb_seek_abs(OnnxPbStream *s, int64_t target) {
    if (target < 0 || target > s->file_size) return 0;
    if (xum_fseek64(s->fp, target, SEEK_SET) != 0) return 0;
    s->pos = target;
    return 1;
}

static int pb_skip_field(OnnxPbStream *s, int64_t limit_end, uint32_t wire_type) {
    if (wire_type == 0) {
        uint64_t dummy = 0;
        return pb_read_varint(s, limit_end, &dummy);
    }
    if (wire_type == 1) {
        return pb_skip_bytes(s, limit_end, 8);
    }
    if (wire_type == 2) {
        uint64_t len = 0;
        if (!pb_read_varint(s, limit_end, &len)) return 0;
        if (len > (uint64_t)(limit_end - s->pos)) return 0;
        return pb_skip_bytes(s, limit_end, (int64_t)len);
    }
    if (wire_type == 5) {
        return pb_skip_bytes(s, limit_end, 4);
    }
    return 0; // wire types 3, 4, 6, 7 are invalid/unsupported in ONNX proto3
}

static int pb_read_string(OnnxPbStream *s, int64_t limit_end, uint64_t field_len,
                          char *dst, size_t dst_cap) {
    if (field_len > (uint64_t)(limit_end - s->pos)) return 0;
    size_t to_read = 0;
    if (dst && dst_cap > 1) {
        to_read = (field_len < (uint64_t)(dst_cap - 1)) ? (size_t)field_len : (dst_cap - 1);
        if (to_read > 0) {
            if (fread(dst, 1, to_read, s->fp) != to_read) return 0;
            s->pos += (int64_t)to_read;
        }
        dst[to_read] = '\0';
    }
    uint64_t rem = field_len - (uint64_t)to_read;
    if (rem > 0) {
        if (!pb_skip_bytes(s, limit_end, (int64_t)rem)) return 0;
    }
    return 1;
}

static int parse_graph_proto(OnnxPbStream *s, int64_t graph_end,
                             char *graph_name, size_t graph_name_cap) {
    while (s->pos < graph_end) {
        uint64_t tag = 0;
        if (!pb_read_varint(s, graph_end, &tag)) return 0;
        uint64_t field_num = tag >> 3;
        uint32_t wire_type = (uint32_t)(tag & 7u);
        if (field_num == 0) return 0;

        if (field_num == 2 && wire_type == 2) {
            uint64_t len = 0;
            if (!pb_read_varint(s, graph_end, &len)) return 0;
            if (!pb_read_string(s, graph_end, len, graph_name, graph_name_cap)) return 0;
            // Jump directly past remaining graph payload (avoids scanning large tensor weights)
            return pb_seek_abs(s, graph_end);
        } else {
            if (!pb_skip_field(s, graph_end, wire_type)) return 0;
        }
    }
    return 1;
}

static int parse_opset_proto(OnnxPbStream *s, int64_t opset_end,
                             char *domain_out, size_t domain_cap, int64_t *ver_out) {
    if (domain_out && domain_cap > 0) domain_out[0] = '\0';
    *ver_out = 0;

    while (s->pos < opset_end) {
        uint64_t tag = 0;
        if (!pb_read_varint(s, opset_end, &tag)) return 0;
        uint64_t field_num = tag >> 3;
        uint32_t wire_type = (uint32_t)(tag & 7u);
        if (field_num == 0) return 0;

        if (field_num == 1 && wire_type == 2) {
            uint64_t len = 0;
            if (!pb_read_varint(s, opset_end, &len)) return 0;
            if (!pb_read_string(s, opset_end, len, domain_out, domain_cap)) return 0;
        } else if (field_num == 2 && wire_type == 0) {
            uint64_t v = 0;
            if (!pb_read_varint(s, opset_end, &v)) return 0;
            *ver_out = (int64_t)v;
        } else {
            if (!pb_skip_field(s, opset_end, wire_type)) return 0;
        }
    }
    return 1;
}

// ===================== Exported ONNX Bridge ABI =====================

XUM_EXPORT int64_t xum_onnx_available(void) {
    xum_call_once(&g_ort_once, load_onnx_once);
    return g_ort.available ? 1 : 0;
}

XUM_EXPORT int64_t xum_onnx_runtime_version(char *out_buf, int64_t cap) {
    xum_call_once(&g_ort_once, load_onnx_once);
    if (!out_buf || cap <= 0) return 0;
    const char *ver = g_ort.available ? g_ort.version : "not-installed";
    size_t len = strlen(ver);
    size_t max_copy = (size_t)(cap - 1);
    if (len > max_copy) len = max_copy;
    if (len > 0) memcpy(out_buf, ver, len);
    out_buf[len] = '\0';
    return (int64_t)len;
}

XUM_EXPORT int64_t xum_onnx_providers_json(char *out_json, int64_t cap) {
    xum_call_once(&g_ort_once, load_onnx_once);
    if (!out_json || cap <= 1) return -1;

    char ver_esc[128];
    char lib_esc[1024];
    onnx_json_escape(g_ort.available ? g_ort.version : "not-installed", ver_esc, sizeof(ver_esc));
    onnx_json_escape(g_ort.available ? g_ort.lib_path : "", lib_esc, sizeof(lib_esc));

    const char *provs[8];
    int n_provs = 0;
    if (g_ort.has_cuda)     provs[n_provs++] = "CUDAExecutionProvider";
    if (g_ort.has_tensorrt) provs[n_provs++] = "TensorrtExecutionProvider";
    if (g_ort.has_rocm)     provs[n_provs++] = "ROCMExecutionProvider";
    if (g_ort.has_directml) provs[n_provs++] = "DmlExecutionProvider";
    if (g_ort.has_coreml)   provs[n_provs++] = "CoreMLExecutionProvider";
    provs[n_provs++] = "CPUExecutionProvider";

    char prov_buf[512];
    size_t ppos = 0;
    prov_buf[0] = '\0';
    for (int i = 0; i < n_provs; i++) {
        int w = snprintf(prov_buf + ppos, sizeof(prov_buf) - ppos,
                         "%s\"%s\"", (i > 0) ? "," : "", provs[i]);
        if (w <= 0 || ppos + (size_t)w >= sizeof(prov_buf)) break;
        ppos += (size_t)w;
    }

    int n = snprintf(
        out_json, (size_t)cap,
        "{\"available\":%s,\"version\":\"%s\",\"lib_path\":\"%s\",\"providers\":[%s]}",
        g_ort.available ? "true" : "false",
        ver_esc,
        lib_esc,
        prov_buf);

    if (n < 0 || (int64_t)n >= cap) {
        out_json[cap - 1] = '\0';
        return -1;
    }
    return (int64_t)n;
}

XUM_EXPORT int64_t xum_onnx_inspect_model(const char *model_path, char *out_json, int64_t cap) {
    xum_call_once(&g_ort_once, load_onnx_once);
    if (!model_path || !model_path[0] || !out_json || cap <= 1) return -1;

    FILE *fp = xum_fopen(model_path, "rb");
    if (!fp) return -2;

    if (xum_fseek64(fp, 0, SEEK_END) != 0) {
        fclose(fp);
        return -3;
    }
    int64_t file_bytes = xum_ftell64(fp);
    if (file_bytes < 0 || xum_fseek64(fp, 0, SEEK_SET) != 0) {
        fclose(fp);
        return -3;
    }

    int64_t ir_version = 0;
    int64_t model_version = 0;
    int64_t opset = 0;
    int     has_default_opset = 0;
    int     has_graph = 0;
    char    producer_name[128] = {0};
    char    producer_ver[64] = {0};
    char    domain[128] = {0};
    char    graph_name[128] = {0};

    OnnxPbStream stream;
    stream.fp = fp;
    stream.pos = 0;
    stream.file_size = file_bytes;

    int parse_ok = (file_bytes > 0) ? 1 : 0;
    while (parse_ok && stream.pos < file_bytes) {
        uint64_t tag = 0;
        if (!pb_read_varint(&stream, file_bytes, &tag)) {
            parse_ok = 0;
            break;
        }
        uint64_t field_num = tag >> 3;
        uint32_t wire_type = (uint32_t)(tag & 7u);
        if (field_num == 0) {
            parse_ok = 0;
            break;
        }

        if (field_num == 1 && wire_type == 0) {
            uint64_t v = 0;
            if (!pb_read_varint(&stream, file_bytes, &v)) { parse_ok = 0; break; }
            ir_version = (int64_t)v;
        } else if (field_num == 2 && wire_type == 2) {
            uint64_t len = 0;
            if (!pb_read_varint(&stream, file_bytes, &len) ||
                !pb_read_string(&stream, file_bytes, len, producer_name, sizeof(producer_name))) {
                parse_ok = 0; break;
            }
        } else if (field_num == 3 && wire_type == 2) {
            uint64_t len = 0;
            if (!pb_read_varint(&stream, file_bytes, &len) ||
                !pb_read_string(&stream, file_bytes, len, producer_ver, sizeof(producer_ver))) {
                parse_ok = 0; break;
            }
        } else if (field_num == 4 && wire_type == 2) {
            uint64_t len = 0;
            if (!pb_read_varint(&stream, file_bytes, &len) ||
                !pb_read_string(&stream, file_bytes, len, domain, sizeof(domain))) {
                parse_ok = 0; break;
            }
        } else if (field_num == 5 && wire_type == 0) {
            uint64_t v = 0;
            if (!pb_read_varint(&stream, file_bytes, &v)) { parse_ok = 0; break; }
            model_version = (int64_t)v;
        } else if (field_num == 7 && wire_type == 2) {
            uint64_t len = 0;
            if (!pb_read_varint(&stream, file_bytes, &len) ||
                len > (uint64_t)(file_bytes - stream.pos)) {
                parse_ok = 0; break;
            }
            int64_t graph_end = stream.pos + (int64_t)len;
            has_graph = 1;
            if (!parse_graph_proto(&stream, graph_end, graph_name, sizeof(graph_name))) {
                parse_ok = 0; break;
            }
        } else if (field_num == 8 && wire_type == 2) {
            uint64_t len = 0;
            if (!pb_read_varint(&stream, file_bytes, &len) ||
                len > (uint64_t)(file_bytes - stream.pos)) {
                parse_ok = 0; break;
            }
            int64_t opset_end = stream.pos + (int64_t)len;
            char op_domain[128];
            int64_t op_ver = 0;
            if (!parse_opset_proto(&stream, opset_end, op_domain, sizeof(op_domain), &op_ver)) {
                parse_ok = 0; break;
            }
            if (op_ver > 0) {
                int is_default = (op_domain[0] == '\0' || strcmp(op_domain, "ai.onnx") == 0);
                if (is_default) {
                    opset = op_ver;
                    has_default_opset = 1;
                } else if (!has_default_opset && opset == 0) {
                    opset = op_ver;
                }
            }
        } else {
            if (!pb_skip_field(&stream, file_bytes, wire_type)) {
                parse_ok = 0; break;
            }
        }
    }

    fclose(fp);
    (void)model_version;
    (void)domain;

    int valid_ir = (ir_version >= 1 && ir_version <= 1000);
    int valid = (parse_ok && (valid_ir || has_graph || opset > 0)) ? 1 : 0;

    char producer[200];
    if (producer_name[0] && producer_ver[0]) {
        snprintf(producer, sizeof(producer), "%s %s", producer_name, producer_ver);
    } else if (producer_name[0]) {
        snprintf(producer, sizeof(producer), "%s", producer_name);
    } else if (producer_ver[0]) {
        snprintf(producer, sizeof(producer), "%s", producer_ver);
    } else {
        producer[0] = '\0';
    }

    char path_esc[1024];
    char prod_esc[400];
    char graph_esc[256];
    onnx_json_escape(model_path, path_esc, sizeof(path_esc));
    onnx_json_escape(valid ? producer : "", prod_esc, sizeof(prod_esc));
    onnx_json_escape(valid ? graph_name : "", graph_esc, sizeof(graph_esc));

    int n = snprintf(
        out_json, (size_t)cap,
        "{\"model_path\":\"%s\",\"valid\":%s,\"file_bytes\":%" PRId64 ","
        "\"ir_version\":%" PRId64 ",\"opset\":%" PRId64 ","
        "\"producer\":\"%s\",\"graph_name\":\"%s\",\"runtime_loaded\":%s}",
        path_esc,
        valid ? "true" : "false",
        file_bytes,
        valid ? ir_version : (int64_t)0,
        valid ? opset : (int64_t)0,
        prod_esc,
        graph_esc,
        g_ort.available ? "true" : "false");

    if (n < 0 || (int64_t)n >= cap) {
        out_json[cap - 1] = '\0';
        return -1;
    }
    return (int64_t)n;
}

// ===================== Live ONNX Runtime Session Inference =====================

typedef struct {
    XumOrtVtable fn;
    void   *env;
    void   *ort_sess;
    void   *mem_info;
    char    active_provider[64];
    char    input_name[256];
    char    output_name[256];
    int     is_nhwc;
    int64_t model_w;
    int64_t model_h;
    int64_t frames_run;
    double  total_ms;
    float   *in_f32_buf;
    size_t   in_f32_cap;
    uint8_t *tmp_out_buf;
    size_t   tmp_out_cap;
    uint8_t *res_in_buf;
    size_t   res_in_cap;
    uint8_t *res_out_buf;
    size_t   res_out_cap;
    float    u8_lut[256];
    float    u8_lut_scale;
} XumOnnxSession;

static void onnx_set_err(char *err_buf, int64_t err_cap, const char *msg) {
    if (!err_buf || err_cap <= 0) return;
    if (!msg) {
        err_buf[0] = '\0';
        return;
    }
    snprintf(err_buf, (size_t)err_cap, "%s", msg);
}

static double onnx_now_ms(void) {
#if XUM_OS_WINDOWS
    LARGE_INTEGER freq, cnt;
    if (QueryPerformanceFrequency(&freq) && freq.QuadPart > 0 && QueryPerformanceCounter(&cnt)) {
        return ((double)cnt.QuadPart * 1000.0) / (double)freq.QuadPart;
    }
    return (double)GetTickCount64();
#else
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) == 0) {
        return (double)ts.tv_sec * 1000.0 + (double)ts.tv_nsec / 1000000.0;
    }
    return 0.0;
#endif
}

static int ort_resolve_vtable(const void *const *vt, XumOrtVtable *out) {
    if (!vt || !out) return 0;
    memset(out, 0, sizeof(*out));
    XUM_ORT_FN(vt,   2, out->GetErrorMessage);
    XUM_ORT_FN(vt,   3, out->CreateEnv);
    XUM_ORT_FN(vt,   8, out->CreateSessionFromArray);
    XUM_ORT_FN(vt,   9, out->Run);
    XUM_ORT_FN(vt,  10, out->CreateSessionOptions);
    XUM_ORT_FN(vt,  23, out->SetSessionGraphOptimizationLevel);
    XUM_ORT_FN(vt,  24, out->SetIntraOpNumThreads);
    XUM_ORT_FN(vt,  30, out->SessionGetInputCount);
    XUM_ORT_FN(vt,  31, out->SessionGetOutputCount);
    XUM_ORT_FN(vt,  33, out->SessionGetInputTypeInfo);
    XUM_ORT_FN(vt,  34, out->SessionGetOutputTypeInfo);
    XUM_ORT_FN(vt,  36, out->SessionGetInputName);
    XUM_ORT_FN(vt,  37, out->SessionGetOutputName);
    XUM_ORT_FN(vt,  49, out->CreateTensorWithDataAsOrtValue);
    XUM_ORT_FN(vt,  51, out->GetTensorMutableData);
    XUM_ORT_FN(vt,  55, out->CastTypeInfoToTensorInfo);
    XUM_ORT_FN(vt,  60, out->GetTensorElementType);
    XUM_ORT_FN(vt,  61, out->GetDimensionsCount);
    XUM_ORT_FN(vt,  62, out->GetDimensions);
    XUM_ORT_FN(vt,  65, out->GetTensorTypeAndShape);
    XUM_ORT_FN(vt,  69, out->CreateCpuMemoryInfo);
    XUM_ORT_FN(vt,  76, out->AllocatorFree);
    XUM_ORT_FN(vt,  78, out->GetAllocatorWithDefaultOptions);
    XUM_ORT_FN(vt,  92, out->ReleaseEnv);
    XUM_ORT_FN(vt,  93, out->ReleaseStatus);
    XUM_ORT_FN(vt,  94, out->ReleaseMemoryInfo);
    XUM_ORT_FN(vt,  95, out->ReleaseSession);
    XUM_ORT_FN(vt,  96, out->ReleaseValue);
    XUM_ORT_FN(vt,  98, out->ReleaseTypeInfo);
    XUM_ORT_FN(vt,  99, out->ReleaseTensorTypeAndShapeInfo);
    XUM_ORT_FN(vt, 100, out->ReleaseSessionOptions);

    if (!out->GetErrorMessage || !out->CreateEnv || !out->CreateSessionFromArray ||
        !out->Run || !out->CreateSessionOptions || !out->SessionGetInputCount ||
        !out->SessionGetOutputCount || !out->SessionGetInputTypeInfo ||
        !out->SessionGetOutputTypeInfo || !out->SessionGetInputName ||
        !out->SessionGetOutputName || !out->CreateTensorWithDataAsOrtValue ||
        !out->GetTensorMutableData || !out->CastTypeInfoToTensorInfo ||
        !out->GetTensorElementType || !out->GetDimensionsCount || !out->GetDimensions ||
        !out->GetTensorTypeAndShape || !out->CreateCpuMemoryInfo || !out->AllocatorFree ||
        !out->GetAllocatorWithDefaultOptions || !out->ReleaseEnv || !out->ReleaseStatus ||
        !out->ReleaseMemoryInfo || !out->ReleaseSession || !out->ReleaseValue ||
        !out->ReleaseTypeInfo || !out->ReleaseTensorTypeAndShapeInfo ||
        !out->ReleaseSessionOptions) {
        return 0;
    }
    return 1;
}

static inline uint8_t onnx_clamp_u8(float v) {
    if (v <= 0.0f) return 0;
    if (v >= 255.0f) return 255;
    return (uint8_t)(v + 0.5f);
}

static inline float onnx_clamp_f255(float v) {
    if (v <= 0.0f) return 0.0f;
    if (v >= 255.0f) return 255.0f;
    return v;
}

static void *onnx_grow_buf(void *buf, size_t *cap, size_t need) {
    if (buf && *cap >= need) return buf;
    size_t alloc_sz = (need > 0) ? need : 1u;
    void *nb = malloc(alloc_sz);
    if (!nb) return NULL;
    free(buf);
    *cap = alloc_sz;
    return nb;
}

static int onnx_rgb24_resize(const uint8_t *src, int64_t sw, int64_t sh,
                             uint8_t *dst, int64_t dw, int64_t dh) {
    if (!src || !dst || sw <= 0 || sh <= 0 || dw <= 0 || dh <= 0) return -1;
    if (sw == dw && sh == dh) {
        memcpy(dst, src, (size_t)sw * (size_t)sh * 3u);
        return 0;
    }

    enum { ONNX_RESIZE_STACK_W = 4096 };
    size_t   st_x0[ONNX_RESIZE_STACK_W];
    size_t   st_x1[ONNX_RESIZE_STACK_W];
    uint16_t st_fx[ONNX_RESIZE_STACK_W];
    size_t   *x0_tbl = st_x0;
    size_t   *x1_tbl = st_x1;
    uint16_t *fx_tbl = st_fx;
    int heap_tbl = 0;

    if (dw > ONNX_RESIZE_STACK_W) {
        x0_tbl = (size_t *)malloc((size_t)dw * sizeof(size_t));
        x1_tbl = (size_t *)malloc((size_t)dw * sizeof(size_t));
        fx_tbl = (uint16_t *)malloc((size_t)dw * sizeof(uint16_t));
        if (!x0_tbl || !x1_tbl || !fx_tbl) {
            free(x0_tbl);
            free(x1_tbl);
            free(fx_tbl);
            return -2;
        }
        heap_tbl = 1;
    }

    const double scale_x = (double)sw / (double)dw;
    const double scale_y = (double)sh / (double)dh;
    const double max_sx = (double)(sw - 1);
    const double max_sy = (double)(sh - 1);

    for (int64_t dx = 0; dx < dw; dx++) {
        double sx = ((double)dx + 0.5) * scale_x - 0.5;
        if (sx < 0.0) sx = 0.0;
        if (sx > max_sx) sx = max_sx;
        int64_t x0 = (int64_t)sx;
        int64_t x1 = (x0 + 1 < sw) ? (x0 + 1) : x0;
        x0_tbl[dx] = (size_t)x0 * 3u;
        x1_tbl[dx] = (size_t)x1 * 3u;
        uint32_t fq = (uint32_t)((sx - (double)x0) * 256.0 + 0.5);
        if (fq > 256u) fq = 256u;
        fx_tbl[dx] = (uint16_t)fq;
    }

    const size_t src_stride = (size_t)sw * 3u;
    const size_t dst_stride = (size_t)dw * 3u;
    for (int64_t dy = 0; dy < dh; dy++) {
        double sy = ((double)dy + 0.5) * scale_y - 0.5;
        if (sy < 0.0) sy = 0.0;
        if (sy > max_sy) sy = max_sy;
        int64_t y0 = (int64_t)sy;
        int64_t y1 = (y0 + 1 < sh) ? (y0 + 1) : y0;
        uint32_t fy1 = (uint32_t)((sy - (double)y0) * 256.0 + 0.5);
        if (fy1 > 256u) fy1 = 256u;
        const uint32_t fy0 = 256u - fy1;

        const uint8_t *row0 = src + (size_t)y0 * src_stride;
        const uint8_t *row1 = src + (size_t)y1 * src_stride;
        uint8_t *dst_row = dst + (size_t)dy * dst_stride;

        for (int64_t dx = 0; dx < dw; dx++) {
            const size_t o0 = x0_tbl[dx];
            const size_t o1 = x1_tbl[dx];
            const uint32_t fx1 = (uint32_t)fx_tbl[dx];
            const uint32_t fx0 = 256u - fx1;
            const uint8_t *p00 = row0 + o0;
            const uint8_t *p01 = row0 + o1;
            const uint8_t *p10 = row1 + o0;
            const uint8_t *p11 = row1 + o1;
            uint8_t *out = dst_row + (size_t)dx * 3u;
            for (int c = 0; c < 3; c++) {
                uint32_t top = (uint32_t)p00[c] * fx0 + (uint32_t)p01[c] * fx1;
                uint32_t bot = (uint32_t)p10[c] * fx0 + (uint32_t)p11[c] * fx1;
                out[c] = (uint8_t)((top * fy0 + bot * fy1 + 32768u) >> 16);
            }
        }
    }

    if (heap_tbl) {
        free(x0_tbl);
        free(x1_tbl);
        free(fx_tbl);
    }
    return 0;
}

static void ort_fail_status(const XumOrtVtable *fn, void *st, char *err_buf, int64_t err_cap) {
    if (!st) return;
    const char *msg = (fn && fn->GetErrorMessage) ? fn->GetErrorMessage(st) : "ONNX Runtime error";
    onnx_set_err(err_buf, err_cap, msg ? msg : "ONNX Runtime error");
    if (fn && fn->ReleaseStatus) fn->ReleaseStatus(st);
}

XUM_EXPORT void *xum_onnx_session_create(const char *model_path, const char *provider,
                                         char *err_buf, int64_t err_cap) {
    onnx_set_err(err_buf, err_cap, "");
    xum_call_once(&g_ort_once, load_onnx_once);

    if (!g_ort.available || !g_ort.api_base || !g_ort.api_base->GetApi) {
        onnx_set_err(err_buf, err_cap, "ONNX Runtime shared library not available");
        return NULL;
    }
    if (!model_path || !model_path[0]) {
        onnx_set_err(err_buf, err_cap, "model_path is empty");
        return NULL;
    }

    const void *const *vt = (const void *const *)g_ort.api_base->GetApi(17);
    if (!vt) vt = (const void *const *)g_ort.api_base->GetApi(14);
    if (!vt) vt = (const void *const *)g_ort.api_base->GetApi(1);
    if (!vt) {
        onnx_set_err(err_buf, err_cap, "OrtApiBase->GetApi returned NULL");
        return NULL;
    }

    XumOnnxSession *s = (XumOnnxSession *)calloc(1, sizeof(XumOnnxSession));
    if (!s) {
        onnx_set_err(err_buf, err_cap, "out of memory");
        return NULL;
    }
    if (!ort_resolve_vtable(vt, &s->fn)) {
        onnx_set_err(err_buf, err_cap, "failed to resolve ONNX Runtime C API vtable");
        free(s);
        return NULL;
    }

    FILE *fp = xum_fopen(model_path, "rb");
    if (!fp) {
        onnx_set_err(err_buf, err_cap, "failed to open model file");
        free(s);
        return NULL;
    }
    if (xum_fseek64(fp, 0, SEEK_END) != 0) {
        fclose(fp);
        onnx_set_err(err_buf, err_cap, "failed to seek model file");
        free(s);
        return NULL;
    }
    int64_t fsz = xum_ftell64(fp);
    if (fsz <= 0 || xum_fseek64(fp, 0, SEEK_SET) != 0) {
        fclose(fp);
        onnx_set_err(err_buf, err_cap, "invalid or empty model file");
        free(s);
        return NULL;
    }
    uint8_t *model_buf = (uint8_t *)malloc((size_t)fsz);
    if (!model_buf) {
        fclose(fp);
        onnx_set_err(err_buf, err_cap, "out of memory reading model file");
        free(s);
        return NULL;
    }
    size_t nread = fread(model_buf, 1, (size_t)fsz, fp);
    fclose(fp);
    if (nread != (size_t)fsz) {
        free(model_buf);
        onnx_set_err(err_buf, err_cap, "short read on model file");
        free(s);
        return NULL;
    }

    void *st = s->fn.CreateEnv(3, "xum_onnx", &s->env);
    if (st || !s->env) {
        ort_fail_status(&s->fn, st, err_buf, err_cap);
        free(model_buf);
        free(s);
        return NULL;
    }

    void *opts = NULL;
    st = s->fn.CreateSessionOptions(&opts);
    if (st || !opts) {
        ort_fail_status(&s->fn, st, err_buf, err_cap);
        s->fn.ReleaseEnv(s->env);
        free(model_buf);
        free(s);
        return NULL;
    }

    if (s->fn.SetSessionGraphOptimizationLevel) {
        void *ost = s->fn.SetSessionGraphOptimizationLevel(opts, 99);
        if (ost) s->fn.ReleaseStatus(ost);
    }
    if (s->fn.SetIntraOpNumThreads) {
        void *tst = s->fn.SetIntraOpNumThreads(opts, 0);
        if (tst) s->fn.ReleaseStatus(tst);
    }

    snprintf(s->active_provider, sizeof(s->active_provider), "cpu");
    int want_coreml = (!provider || !provider[0] ||
                       strcmp(provider, "auto") == 0 ||
                       strcmp(provider, "coreml") == 0 ||
                       strcmp(provider, "CoreMLExecutionProvider") == 0);
    if (want_coreml && g_ort.lib) {
        fn_OrtAppendCoreML append_coreml = NULL;
        XUM_DL_FN(g_ort.lib, "OrtSessionOptionsAppendExecutionProvider_CoreML", append_coreml);
        if (append_coreml) {
            void *cst = append_coreml(opts, 0);
            if (!cst) {
                snprintf(s->active_provider, sizeof(s->active_provider), "coreml");
            } else {
                s->fn.ReleaseStatus(cst);
            }
        }
    }

    st = s->fn.CreateSessionFromArray(s->env, model_buf, (size_t)fsz, opts, &s->ort_sess);
    free(model_buf);
    s->fn.ReleaseSessionOptions(opts);
    if (st || !s->ort_sess) {
        ort_fail_status(&s->fn, st, err_buf, err_cap);
        s->fn.ReleaseEnv(s->env);
        free(s);
        return NULL;
    }

    size_t in_cnt = 0, out_cnt = 0;
    st = s->fn.SessionGetInputCount(s->ort_sess, &in_cnt);
    if (!st) st = s->fn.SessionGetOutputCount(s->ort_sess, &out_cnt);
    if (st || in_cnt == 0 || out_cnt == 0) {
        if (st) ort_fail_status(&s->fn, st, err_buf, err_cap);
        else onnx_set_err(err_buf, err_cap, "ONNX model must have at least 1 input and 1 output");
        s->fn.ReleaseSession(s->ort_sess);
        s->fn.ReleaseEnv(s->env);
        free(s);
        return NULL;
    }

    void *alloc = NULL;
    st = s->fn.GetAllocatorWithDefaultOptions(&alloc);
    if (st || !alloc) {
        ort_fail_status(&s->fn, st, err_buf, err_cap);
        s->fn.ReleaseSession(s->ort_sess);
        s->fn.ReleaseEnv(s->env);
        free(s);
        return NULL;
    }

    char *in_name_raw = NULL;
    char *out_name_raw = NULL;
    st = s->fn.SessionGetInputName(s->ort_sess, 0, alloc, &in_name_raw);
    if (!st && in_name_raw) {
        snprintf(s->input_name, sizeof(s->input_name), "%s", in_name_raw);
        s->fn.AllocatorFree(alloc, in_name_raw);
    } else {
        if (in_name_raw) s->fn.AllocatorFree(alloc, in_name_raw);
        ort_fail_status(&s->fn, st, err_buf, err_cap);
        s->fn.ReleaseSession(s->ort_sess);
        s->fn.ReleaseEnv(s->env);
        free(s);
        return NULL;
    }

    st = s->fn.SessionGetOutputName(s->ort_sess, 0, alloc, &out_name_raw);
    if (!st && out_name_raw) {
        snprintf(s->output_name, sizeof(s->output_name), "%s", out_name_raw);
        s->fn.AllocatorFree(alloc, out_name_raw);
    } else {
        if (out_name_raw) s->fn.AllocatorFree(alloc, out_name_raw);
        ort_fail_status(&s->fn, st, err_buf, err_cap);
        s->fn.ReleaseSession(s->ort_sess);
        s->fn.ReleaseEnv(s->env);
        free(s);
        return NULL;
    }

    void *in_type_info = NULL;
    st = s->fn.SessionGetInputTypeInfo(s->ort_sess, 0, &in_type_info);
    if (!st && in_type_info) {
        const void *tensor_info = NULL;
        void *cst = s->fn.CastTypeInfoToTensorInfo(in_type_info, &tensor_info);
        if (!cst && tensor_info) {
            int elem_type = 0;
            void *et_st = s->fn.GetTensorElementType(tensor_info, &elem_type);
            if (et_st) s->fn.ReleaseStatus(et_st);
            size_t ndims = 0;
            void *dc_st = s->fn.GetDimensionsCount(tensor_info, &ndims);
            if (dc_st) {
                s->fn.ReleaseStatus(dc_st);
            } else if (ndims == 4) {
                int64_t dims[4] = {0, 0, 0, 0};
                void *gd_st = s->fn.GetDimensions(tensor_info, dims, 4);
                if (gd_st) {
                    s->fn.ReleaseStatus(gd_st);
                } else {
                    if (dims[3] == 3) {
                        s->is_nhwc = 1;
                        s->model_h = (dims[1] > 0) ? dims[1] : 0;
                        s->model_w = (dims[2] > 0) ? dims[2] : 0;
                    } else if (dims[1] == 3) {
                        s->is_nhwc = 0;
                        s->model_h = (dims[2] > 0) ? dims[2] : 0;
                        s->model_w = (dims[3] > 0) ? dims[3] : 0;
                    }
                }
            }
        } else if (cst) {
            s->fn.ReleaseStatus(cst);
        }
        s->fn.ReleaseTypeInfo(in_type_info);
    } else if (st) {
        s->fn.ReleaseStatus(st);
    }

    void *out_type_info = NULL;
    void *ost = s->fn.SessionGetOutputTypeInfo(s->ort_sess, 0, &out_type_info);
    if (!ost && out_type_info) {
        s->fn.ReleaseTypeInfo(out_type_info);
    } else if (ost) {
        s->fn.ReleaseStatus(ost);
    }

    st = s->fn.CreateCpuMemoryInfo(0, 0, &s->mem_info);
    if (st || !s->mem_info) {
        ort_fail_status(&s->fn, st, err_buf, err_cap);
        s->fn.ReleaseSession(s->ort_sess);
        s->fn.ReleaseEnv(s->env);
        free(s);
        return NULL;
    }

    return (void *)s;
}

XUM_EXPORT int64_t xum_onnx_session_info_json(void *sess, char *out_json, int64_t cap) {
    if (!out_json || cap <= 1) return -1;
    XumOnnxSession *s = (XumOnnxSession *)sess;
    if (!s) {
        int n = snprintf(
            out_json, (size_t)cap,
            "{\"valid\":false,\"provider\":\"none\",\"runtime_version\":\"not-installed\","
            "\"input_name\":\"\",\"output_name\":\"\",\"layout\":\"nchw\","
            "\"model_width\":0,\"model_height\":0}");
        if (n < 0 || (int64_t)n >= cap) {
            out_json[cap - 1] = '\0';
            return -1;
        }
        return (int64_t)n;
    }

    char prov_esc[128], ver_esc[128], in_esc[512], out_esc[512];
    onnx_json_escape(s->active_provider, prov_esc, sizeof(prov_esc));
    onnx_json_escape(g_ort.available ? g_ort.version : "not-installed", ver_esc, sizeof(ver_esc));
    onnx_json_escape(s->input_name, in_esc, sizeof(in_esc));
    onnx_json_escape(s->output_name, out_esc, sizeof(out_esc));

    int n = snprintf(
        out_json, (size_t)cap,
        "{\"valid\":true,\"provider\":\"%s\",\"runtime_version\":\"%s\","
        "\"input_name\":\"%s\",\"output_name\":\"%s\",\"layout\":\"%s\","
        "\"model_width\":%" PRId64 ",\"model_height\":%" PRId64 "}",
        prov_esc,
        ver_esc,
        in_esc,
        out_esc,
        s->is_nhwc ? "nhwc" : "nchw",
        s->model_w,
        s->model_h);
    if (n < 0 || (int64_t)n >= cap) {
        out_json[cap - 1] = '\0';
        return -1;
    }
    return (int64_t)n;
}

XUM_EXPORT int64_t xum_onnx_session_run_rgb24(void *sess, const uint8_t *in_rgb, int64_t w, int64_t h,
                                              uint8_t *out_rgb, float blend, float input_scale,
                                              char *err_buf, int64_t err_cap) {
    onnx_set_err(err_buf, err_cap, "");
    XumOnnxSession *s = (XumOnnxSession *)sess;
    if (!s || !s->ort_sess || !s->mem_info || !in_rgb || !out_rgb || w <= 0 || h <= 0) {
        onnx_set_err(err_buf, err_cap, "invalid arguments to xum_onnx_session_run_rgb24");
        return -1;
    }

    double t0 = onnx_now_ms();
    int64_t mw = (s->model_w > 0) ? s->model_w : w;
    int64_t mh = (s->model_h > 0) ? s->model_h : h;

    const uint8_t *src_rgb = in_rgb;
    if (mw != w || mh != h) {
        size_t res_in_bytes = (size_t)mw * (size_t)mh * 3u;
        uint8_t *resized_in = (uint8_t *)onnx_grow_buf(s->res_in_buf, &s->res_in_cap, res_in_bytes);
        if (!resized_in) {
            onnx_set_err(err_buf, err_cap, "out of memory allocating input resize buffer");
            return -2;
        }
        s->res_in_buf = resized_in;
        if (onnx_rgb24_resize(in_rgb, w, h, resized_in, mw, mh) != 0) {
            onnx_set_err(err_buf, err_cap, "input resize failed");
            return -2;
        }
        src_rgb = resized_in;
    }

    size_t plane_px = (size_t)mw * (size_t)mh;
    size_t in_elems = plane_px * 3u;
    size_t in_bytes = in_elems * sizeof(float);
    float *in_f32 = (float *)onnx_grow_buf(s->in_f32_buf, &s->in_f32_cap, in_bytes);
    if (!in_f32) {
        onnx_set_err(err_buf, err_cap, "out of memory allocating float32 input tensor");
        return -2;
    }
    s->in_f32_buf = in_f32;

    float sc = (input_scale > 0.0f) ? input_scale : (1.0f / 255.0f);
    if (sc != s->u8_lut_scale) {
        for (int i = 0; i < 256; i++) {
            s->u8_lut[i] = (float)i * sc;
        }
        s->u8_lut_scale = sc;
    }
    const float *lut = s->u8_lut;
    if (s->is_nhwc) {
        for (size_t i = 0; i < in_elems; i++) {
            in_f32[i] = lut[src_rgb[i]];
        }
    } else {
        float *p_r = in_f32;
        float *p_g = in_f32 + plane_px;
        float *p_b = in_f32 + plane_px * 2u;
        for (size_t i = 0; i < plane_px; i++) {
            p_r[i] = lut[src_rgb[i * 3u + 0u]];
            p_g[i] = lut[src_rgb[i * 3u + 1u]];
            p_b[i] = lut[src_rgb[i * 3u + 2u]];
        }
    }

    int64_t in_shape[4];
    if (s->is_nhwc) {
        in_shape[0] = 1; in_shape[1] = mh; in_shape[2] = mw; in_shape[3] = 3;
    } else {
        in_shape[0] = 1; in_shape[1] = 3; in_shape[2] = mh; in_shape[3] = mw;
    }

    void *in_val = NULL;
    void *st = s->fn.CreateTensorWithDataAsOrtValue(
        s->mem_info, in_f32, in_bytes, in_shape, 4, 1, &in_val);
    if (st || !in_val) {
        ort_fail_status(&s->fn, st, err_buf, err_cap);
        return -3;
    }

    const char *in_names[1] = { s->input_name };
    const char *out_names[1] = { s->output_name };
    const void *in_vals[1] = { in_val };
    void *out_val = NULL;

    st = s->fn.Run(s->ort_sess, NULL, in_names, in_vals, 1, out_names, 1, &out_val);
    s->fn.ReleaseValue(in_val);
    in_val = NULL;

    if (st || !out_val) {
        ort_fail_status(&s->fn, st, err_buf, err_cap);
        if (out_val) s->fn.ReleaseValue(out_val);
        return -4;
    }

    void *out_tinfo = NULL;
    st = s->fn.GetTensorTypeAndShape(out_val, &out_tinfo);
    if (st || !out_tinfo) {
        ort_fail_status(&s->fn, st, err_buf, err_cap);
        if (out_tinfo) s->fn.ReleaseTensorTypeAndShapeInfo(out_tinfo);
        s->fn.ReleaseValue(out_val);
        return -5;
    }

    size_t out_ndims = 0;
    int64_t out_dims[8] = {0};
    int64_t ow = mw, oh = mh;
    int out_nhwc = s->is_nhwc;
    void *dc_st = s->fn.GetDimensionsCount(out_tinfo, &out_ndims);
    if (dc_st) {
        s->fn.ReleaseStatus(dc_st);
    } else if (out_ndims == 4) {
        void *gd_st = s->fn.GetDimensions(out_tinfo, out_dims, 4);
        if (gd_st) {
            s->fn.ReleaseStatus(gd_st);
        } else {
            if (s->is_nhwc) {
                if (out_dims[3] == 3) {
                    out_nhwc = 1; oh = out_dims[1]; ow = out_dims[2];
                } else if (out_dims[1] == 3) {
                    out_nhwc = 0; oh = out_dims[2]; ow = out_dims[3];
                }
            } else {
                if (out_dims[1] == 3) {
                    out_nhwc = 0; oh = out_dims[2]; ow = out_dims[3];
                } else if (out_dims[3] == 3) {
                    out_nhwc = 1; oh = out_dims[1]; ow = out_dims[2];
                }
            }
        }
    }
    if (ow <= 0 || oh <= 0) {
        ow = mw;
        oh = mh;
    }

    void *out_data_ptr = NULL;
    st = s->fn.GetTensorMutableData(out_val, &out_data_ptr);
    if (st || !out_data_ptr) {
        ort_fail_status(&s->fn, st, err_buf, err_cap);
        s->fn.ReleaseTensorTypeAndShapeInfo(out_tinfo);
        s->fn.ReleaseValue(out_val);
        return -6;
    }

    const float *out_f32 = (const float *)out_data_ptr;
    size_t out_px = (size_t)ow * (size_t)oh;
    size_t out_bytes = out_px * 3u;
    size_t dst_bytes = (size_t)w * (size_t)h * 3u;
    const float out_mul = (sc <= 1.5f) ? 255.0f : 1.0f;

    float b = blend;
    if (b < 0.0f) b = 0.0f;
    if (b > 1.0f) b = 1.0f;

    if (b <= 0.0001f) {
        s->fn.ReleaseTensorTypeAndShapeInfo(out_tinfo);
        s->fn.ReleaseValue(out_val);
        memcpy(out_rgb, in_rgb, dst_bytes);
    } else if (ow == w && oh == h) {
        if (b >= 0.9999f) {
            if (out_nhwc) {
                for (size_t i = 0; i < out_bytes; i++) {
                    out_rgb[i] = onnx_clamp_u8(out_f32[i] * out_mul);
                }
            } else {
                const float *p_r = out_f32;
                const float *p_g = out_f32 + out_px;
                const float *p_b = out_f32 + out_px * 2u;
                for (size_t i = 0; i < out_px; i++) {
                    out_rgb[i * 3u + 0u] = onnx_clamp_u8(p_r[i] * out_mul);
                    out_rgb[i * 3u + 1u] = onnx_clamp_u8(p_g[i] * out_mul);
                    out_rgb[i * 3u + 2u] = onnx_clamp_u8(p_b[i] * out_mul);
                }
            }
        } else {
            const float inv_b = 1.0f - b;
            if (out_nhwc) {
                for (size_t i = 0; i < out_bytes; i++) {
                    float v = onnx_clamp_f255(out_f32[i] * out_mul);
                    out_rgb[i] = onnx_clamp_u8((float)in_rgb[i] * inv_b + v * b);
                }
            } else {
                const float *p_r = out_f32;
                const float *p_g = out_f32 + out_px;
                const float *p_b = out_f32 + out_px * 2u;
                for (size_t i = 0; i < out_px; i++) {
                    size_t idx = i * 3u;
                    float vr = onnx_clamp_f255(p_r[i] * out_mul);
                    float vg = onnx_clamp_f255(p_g[i] * out_mul);
                    float vb = onnx_clamp_f255(p_b[i] * out_mul);
                    out_rgb[idx + 0u] = onnx_clamp_u8((float)in_rgb[idx + 0u] * inv_b + vr * b);
                    out_rgb[idx + 1u] = onnx_clamp_u8((float)in_rgb[idx + 1u] * inv_b + vg * b);
                    out_rgb[idx + 2u] = onnx_clamp_u8((float)in_rgb[idx + 2u] * inv_b + vb * b);
                }
            }
        }
        s->fn.ReleaseTensorTypeAndShapeInfo(out_tinfo);
        s->fn.ReleaseValue(out_val);
    } else {
        uint8_t *tmp_out = (uint8_t *)onnx_grow_buf(s->tmp_out_buf, &s->tmp_out_cap, out_bytes);
        if (!tmp_out) {
            s->fn.ReleaseTensorTypeAndShapeInfo(out_tinfo);
            s->fn.ReleaseValue(out_val);
            onnx_set_err(err_buf, err_cap, "out of memory allocating output rgb24 buffer");
            return -2;
        }
        s->tmp_out_buf = tmp_out;

        if (out_nhwc) {
            for (size_t i = 0; i < out_bytes; i++) {
                tmp_out[i] = onnx_clamp_u8(out_f32[i] * out_mul);
            }
        } else {
            const float *p_r = out_f32;
            const float *p_g = out_f32 + out_px;
            const float *p_b = out_f32 + out_px * 2u;
            for (size_t i = 0; i < out_px; i++) {
                tmp_out[i * 3u + 0u] = onnx_clamp_u8(p_r[i] * out_mul);
                tmp_out[i * 3u + 1u] = onnx_clamp_u8(p_g[i] * out_mul);
                tmp_out[i * 3u + 2u] = onnx_clamp_u8(p_b[i] * out_mul);
            }
        }

        s->fn.ReleaseTensorTypeAndShapeInfo(out_tinfo);
        s->fn.ReleaseValue(out_val);

        uint8_t *resized_out = (uint8_t *)onnx_grow_buf(s->res_out_buf, &s->res_out_cap, dst_bytes);
        if (!resized_out) {
            onnx_set_err(err_buf, err_cap, "out of memory allocating output resize buffer");
            return -2;
        }
        s->res_out_buf = resized_out;
        if (onnx_rgb24_resize(tmp_out, ow, oh, resized_out, w, h) != 0) {
            onnx_set_err(err_buf, err_cap, "output resize failed");
            return -2;
        }

        if (b >= 0.9999f) {
            memcpy(out_rgb, resized_out, dst_bytes);
        } else {
            float inv_b = 1.0f - b;
            for (size_t i = 0; i < dst_bytes; i++) {
                out_rgb[i] = onnx_clamp_u8((float)in_rgb[i] * inv_b + (float)resized_out[i] * b);
            }
        }
    }

    double elapsed_ms = onnx_now_ms() - t0;
    if (elapsed_ms < 0.0) elapsed_ms = 0.0;
    s->frames_run++;
    s->total_ms += elapsed_ms;
    return 0;
}

XUM_EXPORT int64_t xum_onnx_session_stats_json(void *sess, char *out_json, int64_t cap) {
    if (!out_json || cap <= 1) return -1;
    XumOnnxSession *s = (XumOnnxSession *)sess;
    if (!s) return -1;

    char prov_esc[128];
    onnx_json_escape(s->active_provider, prov_esc, sizeof(prov_esc));
    double avg_ms = (s->frames_run > 0) ? (s->total_ms / (double)s->frames_run) : 0.0;

    int n = snprintf(
        out_json, (size_t)cap,
        "{\"frames_run\":%" PRId64 ",\"total_ms\":%.3f,\"avg_ms\":%.3f,\"provider\":\"%s\"}",
        s->frames_run,
        s->total_ms,
        avg_ms,
        prov_esc);
    if (n < 0 || (int64_t)n >= cap) {
        out_json[cap - 1] = '\0';
        return -1;
    }
    return (int64_t)n;
}

XUM_EXPORT void xum_onnx_session_destroy(void *sess) {
    XumOnnxSession *s = (XumOnnxSession *)sess;
    if (!s) return;
    if (s->mem_info && s->fn.ReleaseMemoryInfo) s->fn.ReleaseMemoryInfo(s->mem_info);
    if (s->ort_sess && s->fn.ReleaseSession) s->fn.ReleaseSession(s->ort_sess);
    if (s->env && s->fn.ReleaseEnv) s->fn.ReleaseEnv(s->env);
    free(s->in_f32_buf);
    free(s->tmp_out_buf);
    free(s->res_in_buf);
    free(s->res_out_buf);
    free(s);
}
