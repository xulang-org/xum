#ifndef XUM_COREML_ABI_H
#define XUM_COREML_ABI_H

#include <stdint.h>

// Shared C ABI contract for M37 Zero-Copy Apple CoreML Neural Video Engine (`xum_metal_coreml.m`).
// Compute unit selectors for `compute_units`:
#define XUM_COREML_UNITS_ALL 0 // MLComputeUnitsAll (ANE + GPU + CPU)
#define XUM_COREML_UNITS_ANE 1 // MLComputeUnitsCPUAndNeuralEngine
#define XUM_COREML_UNITS_GPU 2 // MLComputeUnitsCPUAndGPU
#define XUM_COREML_UNITS_CPU 3 // MLComputeUnitsCPUOnly

// Returns 1 if CoreML + Metal are available on host, 0 otherwise.
int64_t xum_coreml_available(void);

// Inspect any .mlmodel, .mlpackage, or .mlmodelc (auto-compiles .mlmodel/.mlpackage into temp cache).
// Writes JSON into out_json:
//   {"model_path":"...","input_name":"...","output_name":"...","in_w":640,"in_h":360,"out_w":640,"out_h":360,"color_space":"rgb|bgr|gray","valid":true}
// Returns bytes written (>0) or <0 on error.
int64_t xum_coreml_inspect(const char *model_path, char *out_json, int64_t cap);

// Create a zero-copy VideoToolbox -> Metal -> CoreML ANE/GPU -> Metal -> VideoToolbox neural video pipe.
// src_codec: low byte = codec (1=H264, 2=HEVC), bit 8 (256) = 10-bit P010 input.
// dst_codec: low byte = codec (1=H264, 2=HEVC, 6=ProRes), bits 8..9 = HDR mode (0=SDR, 1=PQ, 2=HLG).
// blend: 0.0..1.0 mix between original video (0.0) and CoreML output (1.0).
void   *xum_cml_pipe_create(const char *model_path, int64_t compute_units,
                            int64_t src_codec, int64_t dst_codec,
                            int64_t src_w, int64_t src_h, int64_t dst_w, int64_t dst_h,
                            const uint8_t *ed, int64_t ed_len, int64_t has_bf,
                            int64_t timescale, int64_t bitrate_bps, int64_t gop,
                            float quality, float blend, const char *out_vdat_path);
int64_t xum_cml_pipe_feed(void *h, const uint8_t *pkt, int64_t sz,
                          int64_t pts, int64_t dts, int64_t dur, int64_t ts);
int64_t xum_cml_pipe_flush_dec(void *h);
// Pops 1 decoded IOSurface frame, runs Metal -> CoreML prediction -> Metal blend+encode.
// Returns 0 on frame encoded, 1 on clean EOF, <0 on error.
int64_t xum_cml_pipe_step(void *h, int64_t out_pts, int64_t out_dur);
int64_t xum_cml_pipe_finish(void *h);
int64_t xum_cml_pipe_extra_len(void *h);
int64_t xum_cml_pipe_extra_copy(void *h, uint8_t *dst, int64_t cap);
int64_t xum_cml_pipe_sample_count(void *h);
int64_t xum_cml_pipe_sample_field(void *h, int64_t idx, int64_t field);
// key: 0=frames_encoded, 1=zero_copy_frames, 2=coreml_frames, 3=last_err, 4=model_in_w, 5=model_in_h, 6=model_out_w, 7=model_out_h
int64_t xum_cml_pipe_stat(void *h, int64_t key);
void    xum_cml_pipe_destroy(void *h);

#endif
