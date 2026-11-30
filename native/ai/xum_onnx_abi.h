#ifndef XUM_ONNX_ABI_H
#define XUM_ONNX_ABI_H

#include <stdint.h>

// Shared C ABI contract for M38 Cross-Platform ONNX Runtime Dynamic AI Bridge
// (`libxum_onnx_bridge.dylib` / `libxum_onnx_bridge.so` / `xum_onnx_bridge.dll`).
// Dynamically loads libonnxruntime via dlopen / LoadLibraryA with ZERO hard link dependencies.

// Returns 1 if ONNX Runtime shared library is discovered and OrtApi is initialized, 0 otherwise.
int64_t xum_onnx_available(void);

// Writes ONNX Runtime version string (or "not-installed") into out_buf. Returns byte length written.
int64_t xum_onnx_runtime_version(char *out_buf, int64_t cap);

// Writes JSON object describing ONNX Runtime status, version, library path, and available
// Execution Providers (CUDA, DirectML, TensorRT, ROCm, CoreML, CPU) into out_json.
int64_t xum_onnx_providers_json(char *out_json, int64_t cap);

// Validates and inspects a .onnx model file (reads ONNX protobuf header/ir_version/opset/producer
// cleanly even when ONNX Runtime shared library is absent, and queries OrtSession metadata if present).
// Writes compact JSON into out_json. Returns bytes written (>0) or <0 on error.
int64_t xum_onnx_inspect_model(const char *model_path, char *out_json, int64_t cap);

// Creates a live ONNX Runtime inference session from a .onnx file.
// `provider` may be NULL, "", "auto", "coreml", or "cpu".
// Returns an opaque session pointer on success, or NULL on failure (writing details to err_buf).
void   *xum_onnx_session_create(const char *model_path, const char *provider,
                                char *err_buf, int64_t err_cap);

// Writes JSON metadata for an active ONNX session into out_json:
//   {"valid":true,"provider":"...","runtime_version":"...","input_name":"...",
//    "output_name":"...","layout":"nhwc|nchw","model_width":0,"model_height":0}
int64_t xum_onnx_session_info_json(void *sess, char *out_json, int64_t cap);

// Runs packed RGB24 -> float32 tensor -> OrtSession::Run -> packed RGB24 inference,
// with optional bilinear resize (for fixed-dimension models) and blend (0.0..1.0).
// Returns 0 on success, <0 on error (writing details to err_buf).
int64_t xum_onnx_session_run_rgb24(void *sess, const uint8_t *in_rgb, int64_t w, int64_t h,
                                   uint8_t *out_rgb, float blend, float input_scale,
                                   char *err_buf, int64_t err_cap);

// Writes JSON runtime statistics for an active ONNX session into out_json:
//   {"frames_run":0,"total_ms":0.000,"avg_ms":0.000,"provider":"..."}
int64_t xum_onnx_session_stats_json(void *sess, char *out_json, int64_t cap);

// Releases all ONNX Runtime session resources and frees the session handle.
void    xum_onnx_session_destroy(void *sess);

#endif
