#ifndef XUM_PORTABLE_ABI_H
#define XUM_PORTABLE_ABI_H

#include <stdint.h>

#ifndef XUM_EXPORT
  #if defined(_WIN32) || defined(_WIN64)
    #define XUM_EXPORT __declspec(dllexport)
  #else
    #define XUM_EXPORT __attribute__((visibility("default")))
  #endif
#endif

// Shared C ABI contract for M38 Cross-Platform Portable GPU/Codec/Pixel Bridge
// (`libxum_portable_media.dylib` / `libxum_portable_media.so` / `xum_portable_media.dll`).
// Zero hard-linked external libraries; discovers Vulkan, D3D12, VA-API, CUDA/NVENC,
// and dynamic codecs at runtime via xum_dl_open.

// Returns 1 when portable bridge is loaded and operational.
int64_t xum_port_available(void);

// Returns bitmask of detected host hardware capabilities:
//   bit 0 (1):  Vulkan GPU compute available
//   bit 1 (2):  Direct3D 12 / DXGI available (Windows)
//   bit 2 (4):  VA-API hardware codec available (Linux)
//   bit 3 (8):  NVIDIA CUDA / NVENC / NVDEC available
//   bit 4 (16): Media Foundation available (Windows)
//   bit 5 (32): libavcodec dynamic runtime available
int64_t xum_port_hw_caps(void);

// Writes detected primary portable GPU device name (e.g. Vulkan physical device name or "cpu-simd")
// into out_buf (null-terminated). Returns byte length written (>=0).
int64_t xum_port_gpu_name(char *out_buf, int64_t cap);

// Writes full JSON probe of cross-platform runtime capabilities into out_json.
// Returns byte length written (>0) or <0 on error.
int64_t xum_port_probe_json(char *out_json, int64_t cap);

// Portable C11 bilinear RGB24 resizer (zero external deps, works identically on macOS/Linux/Windows).
// Returns 0 on success, <0 on invalid args.
int64_t xum_port_rgb24_resize(const uint8_t *src_rgb, int64_t src_w, int64_t src_h,
                              uint8_t *dst_rgb, int64_t dst_w, int64_t dst_h);

// Portable C11 BT.709 limited-range NV12 -> packed RGB24 conversion.
int64_t xum_port_nv12_to_rgb24(const uint8_t *src_y, int64_t y_stride,
                               const uint8_t *src_uv, int64_t uv_stride,
                               int64_t w, int64_t h, uint8_t *dst_rgb);

// Portable C11 packed RGB24 -> BT.709 limited-range NV12 conversion (even w, h).
int64_t xum_port_rgb24_to_nv12(const uint8_t *src_rgb, int64_t w, int64_t h,
                               uint8_t *dst_y, int64_t y_stride,
                               uint8_t *dst_uv, int64_t uv_stride);

// Portable C11 crop + bilinear RGB24 resize from sub-rectangle (cx, cy, cw, ch) to (dst_w, dst_h).
// Returns 0 on success, <0 on invalid args.
int64_t xum_port_rgb24_crop_scale(const uint8_t *src_rgb, int64_t src_w, int64_t src_h,
                                  int64_t cx, int64_t cy, int64_t cw, int64_t ch,
                                  uint8_t *dst_rgb, int64_t dst_w, int64_t dst_h);

// Portable C11 in-place RGB24 color grade & creative VFX pipeline:
// separable H+V box blur, 3x3 unsharp sharpen, exposure, contrast, BT.709 saturation,
// gamma, sepia matrix blend, radial vignette, posterize (>=2), and invert (!=0).
// Neutral values: exposure=0, contrast=1, saturation=1, gamma=1, sharpen=0, blur_radius=0,
// vignette=0, sepia=0, posterize_levels=0, invert=0.
int64_t xum_port_rgb24_grade_fx(uint8_t *rgb, int64_t w, int64_t h,
                                float exposure, float contrast, float saturation, float gamma,
                                float sharpen, float blur_radius, float vignette, float sepia,
                                int64_t posterize_levels, int64_t invert);

// Computes Mean Absolute Difference across w*h*3 bytes of two RGB24 buffers,
// returning (int64_t)(mad * 10000.0 + 0.5) (or <0 on invalid args).
int64_t xum_port_rgb24_mad_x10000(const uint8_t *a_rgb, const uint8_t *b_rgb,
                                  int64_t w, int64_t h);

// ===================== Portable Dynamic libavcodec Video Codec ABI =====================

// Returns bitmask of dynamically available libavcodec video codecs:
//   bit 0 (1):  H.264 decoder ("h264")
//   bit 1 (2):  HEVC decoder ("hevc")
//   bit 2 (4):  AV1 decoder ("libdav1d" or "av1")
//   bit 3 (8):  H.264 encoder ("libx264")
//   bit 4 (16): HEVC encoder ("libx265")
//   bit 5 (32): AV1 encoder ("libsvtav1")
int64_t xum_port_video_codec_caps(void);

// Portable dynamic video decoder (codec_id: 1=H264, 2=HEVC, 3=AV1, 4=VP9).
void   *xum_pvdec_create(int64_t codec_id, int64_t src_w, int64_t src_h,
                         const uint8_t *extradata, int64_t extra_len,
                         int64_t out_w, int64_t out_h);
int64_t xum_pvdec_feed(void *handle, const uint8_t *data, int64_t size, int64_t pts, int64_t dts);
int64_t xum_pvdec_flush(void *handle);
int64_t xum_pvdec_ready(void *handle);
int64_t xum_pvdec_pop_rgb24(void *handle, uint8_t *dst_rgb, int64_t cap, int64_t *out_pts);
int64_t xum_pvdec_set_min_pts(void *handle, int64_t min_pts);
void    xum_pvdec_destroy(void *handle);

// Portable dynamic video encoder (codec_id: 1=H264/libx264, 2=HEVC/libx265, 3=AV1/libsvtav1).
// Field index for xum_pvenc_sample_field: 0=offset, 1=size, 2=pts, 3=dts, 4=duration, 5=is_key.
void   *xum_pvenc_create(int64_t codec_id, int64_t w, int64_t h,
                         int64_t fps_num, int64_t fps_den, int64_t bitrate_bps,
                         int64_t gop, const char *vdat_path);
int64_t xum_pvenc_feed_rgb24(void *handle, const uint8_t *rgb24, int64_t pts, int64_t dur);
int64_t xum_pvenc_feed_rgba(void *handle, const uint8_t *rgba, int64_t pts, int64_t dur);
int64_t xum_pvenc_flush(void *handle);
int64_t xum_pvenc_extradata_len(void *handle);
int64_t xum_pvenc_extradata_copy(void *handle, uint8_t *dst, int64_t cap);
int64_t xum_pvenc_sample_count(void *handle);
int64_t xum_pvenc_sample_field(void *handle, int64_t idx, int64_t field);
void    xum_pvenc_destroy(void *handle);

XUM_EXPORT void   *xum_pvenc_create_live(int64_t codec_id, int64_t w, int64_t h,
                                         int64_t fps_num, int64_t fps_den,
                                         int64_t bitrate_kbps, int64_t maxrate_kbps,
                                         int64_t bufsize_kbps, int64_t gop, int64_t zerolatency);
XUM_EXPORT int64_t xum_pvenc_pop_packet(void *handle, uint8_t *dst, int64_t dst_cap, int64_t *out_meta);
XUM_EXPORT int64_t xum_pvenc_set_bitrate(void *handle, int64_t bitrate_kbps,
                                         int64_t maxrate_kbps, int64_t bufsize_kbps);

// ===================== M41 SIMD Pixel Pack & Fused Video Transcode Pipeline ABI =====================

XUM_EXPORT int64_t xum_port_rgb24_to_rgba32(const uint8_t *src_rgb, uint8_t *dst_rgba, int64_t num_pixels);
XUM_EXPORT int64_t xum_port_rgba32_to_rgb24(const uint8_t *src_rgba, uint8_t *dst_rgb, int64_t num_pixels);
// SIMD linear blend: if b_rgb != NULL, dst[i] = (a[i]*(256-wb_q8) + b[i]*wb_q8) >> 8;
// if b_rgb == NULL, dst[i] = (a[i]*wb_q8) >> 8 (fast cinema fade-to-black).
XUM_EXPORT int64_t xum_port_rgb24_lerp(const uint8_t *a_rgb, const uint8_t *b_rgb,
                                       uint8_t *dst_rgb, int64_t nbytes, int64_t wb_q8);

typedef struct {
    int64_t src_codec;
    int64_t dst_codec;
    int64_t src_w;
    int64_t src_h;
    int64_t crop_x;
    int64_t crop_y;
    int64_t crop_w;
    int64_t crop_h;
    int64_t dst_w;
    int64_t dst_h;
    int64_t fps_num;
    int64_t fps_den;
    int64_t bitrate_bps;
    int64_t gop;
    int64_t threads;
    int64_t has_crop;
    int64_t grade_active;
    int64_t posterize_levels;
    int64_t invert;
    float   exposure;
    float   contrast;
    float   saturation;
    float   gamma;
    float   sharpen;
    float   blur_radius;
    float   vignette;
    float   sepia;
    int64_t hw_enc_mode; // 0=CPU software, 1=auto HW with SW fallback, 2=force HW
} XumPvPipeConfig;

// Fused decode -> direct YUV crop/scale (or RGB24 grade_fx) -> 4-slot ring -> threaded encode pipeline.
// Field index for xum_pvpipe_sample_field: 0=offset, 1=size, 2=pts, 3=dts, 4=duration, 5=is_key.
// Key for xum_pvpipe_stat: 0=decoded_frames, 1=encoded_packets, 2=direct_yuv_frames,
//                          3=graded_frames, 4=out_bytes, 5=last_err.
XUM_EXPORT void   *xum_pvpipe_create(const XumPvPipeConfig *cfg,
                                     const uint8_t *src_extradata, int64_t src_extra_len,
                                     const char *vdat_path);
XUM_EXPORT void   *xum_pvpipe_create_ex(const XumPvPipeConfig *cfg,
                                        const uint8_t *src_extradata, int64_t src_extra_len,
                                        const char *vdat_path, const char *enc_opts);
XUM_EXPORT int64_t xum_pvpipe_feed(void *handle, const uint8_t *data, int64_t size,
                                   int64_t pts, int64_t dts);
XUM_EXPORT int64_t xum_pvpipe_flush(void *handle);
XUM_EXPORT int64_t xum_pvpipe_extradata_len(void *handle);
XUM_EXPORT int64_t xum_pvpipe_extradata_copy(void *handle, uint8_t *dst, int64_t cap);
XUM_EXPORT int64_t xum_pvpipe_sample_count(void *handle);
XUM_EXPORT int64_t xum_pvpipe_sample_field(void *handle, int64_t idx, int64_t field);
XUM_EXPORT int64_t xum_pvpipe_stat(void *handle, int64_t key);
// Writes active encoder name used by xum_pvpipe (e.g. "h264_videotoolbox", "h264_nvenc", "libx264")
// into out_buf (null-terminated). Returns byte length written (>=0) or <0 on error.
XUM_EXPORT int64_t xum_pvpipe_encoder_name(void *handle, char *out_buf, int64_t cap);
XUM_EXPORT void    xum_pvpipe_destroy(void *handle);

// ===================== M42 Portable Fast Native Image Codec ABI (PNG / JPEG) =====================
// Caps bitmask returned by xum_port_img_caps():
//   bit 0 (1): zlib dynamic PNG encode/decode available
//   bit 1 (2): libturbojpeg dynamic JPEG encode/decode available
//   bit 2 (4): libavcodec dynamic MJPEG decode available
XUM_EXPORT int64_t xum_port_img_caps(void);

// Probe image header (PNG or JPEG) from memory buffer.
// *out_fmt: 1=PNG, 2=JPEG. Returns 0 on success, <0 on invalid/unsupported.
XUM_EXPORT int64_t xum_port_img_probe(const uint8_t *data, int64_t size,
                                      int64_t *out_w, int64_t *out_h,
                                      int64_t *out_channels, int64_t *out_fmt);

// Decode PNG or JPEG from memory straight into packed RGB24 (dst_cap >= w*h*3).
// Returns 0 on success, -98 on exotic PNG (e.g. Adam7/bit_depth<8), -99 if backend unavailable, <0 on error.
XUM_EXPORT int64_t xum_port_img_decode_rgb24(const uint8_t *data, int64_t size,
                                             uint8_t *dst_rgb, int64_t dst_cap,
                                             int64_t *out_w, int64_t *out_h);

// Decode PNG or JPEG from memory straight into packed RGBA32 (dst_cap >= w*h*4).
XUM_EXPORT int64_t xum_port_img_decode_rgba32(const uint8_t *data, int64_t size,
                                              uint8_t *dst_rgba, int64_t dst_cap,
                                              int64_t *out_w, int64_t *out_h);

// Upper-bound byte capacity required for xum_port_img_encode_png(w, h, channels=3|4).
XUM_EXPORT int64_t xum_port_img_encode_png_bound(int64_t w, int64_t h, int64_t channels);

// Encode packed RGB24 (channels=3) or RGBA32 (channels=4) to standard PNG in dst_png.
// Returns encoded byte length (>0) or <0 on error (-99 if zlib unavailable).
XUM_EXPORT int64_t xum_port_img_encode_png(const uint8_t *pixels, int64_t w, int64_t h,
                                           int64_t channels, uint8_t *dst_png, int64_t dst_cap);

// Encode packed RGB24 (channels=3) or RGBA32 (channels=4) directly to a PNG file on disk (zero Xu FFI copy).
// Returns bytes written (>0) or <0 on error (-99 if zlib unavailable).
XUM_EXPORT int64_t xum_port_img_save_png_file(const char *path, const uint8_t *pixels,
                                              int64_t w, int64_t h, int64_t channels);

// Packs Xu image.RGBA.pix (int64_t per channel, length >= w*h*4) directly to RGBA32 and saves PNG via libz.
// Returns bytes written (>0) or <0 on error (-99 if zlib unavailable).
XUM_EXPORT int64_t xum_port_img_save_png_i64rgba_file(const char *path, const int64_t *pix_i64,
                                                      int64_t w, int64_t h);

// Encode packed RGB24 directly to a JPEG file on disk via libturbojpeg (quality 1..100, default 90).
// Returns bytes written (>0) or <0 on error (-99 if libturbojpeg unavailable).
XUM_EXPORT int64_t xum_port_img_save_jpeg_file(const char *path, const uint8_t *rgb,
                                               int64_t w, int64_t h, int64_t quality);

// Binary stdio streaming helpers (safe across macOS/Linux/Windows including _O_BINARY).
XUM_EXPORT int64_t xum_port_stdin_to_file(const char *path);
XUM_EXPORT int64_t xum_port_file_to_stdout(const char *path);
XUM_EXPORT int64_t xum_port_stdin_read(uint8_t *buf, int64_t len);
XUM_EXPORT int64_t xum_port_stdout_write(const uint8_t *buf, int64_t len);

// Y-plane-only & single-keyframe helpers for cross-platform metrics and thumbnails.
XUM_EXPORT void   *xum_pvdec_create_y(int64_t codec_id, int64_t src_w, int64_t src_h,
                                      const uint8_t *extradata, int64_t extra_len,
                                      int64_t out_w, int64_t out_h);
XUM_EXPORT int64_t xum_pvdec_pop_y(void *handle, uint8_t *dst_y, int64_t cap, int64_t *out_pts);
XUM_EXPORT int64_t xum_pvdec_keyframe_rgb24(int64_t codec_id, int64_t src_w, int64_t src_h,
                                            const uint8_t *extradata, int64_t extra_len,
                                            const uint8_t *pkt, int64_t pkt_len,
                                            int64_t dst_w, int64_t dst_h, uint8_t *out_rgb);

// Hardware-accelerated (ARMv8 Crypto SHA2 / C11) streaming & one-shot SHA-256 (ctx >= 128 bytes).
XUM_EXPORT void    xum_port_sha256_init(void *ctx);
XUM_EXPORT void    xum_port_sha256_update(void *ctx, const uint8_t *data, int64_t len);
XUM_EXPORT int64_t xum_port_sha256_final_hex(void *ctx, char *out_hex65);
XUM_EXPORT int64_t xum_port_sha256_hex(const uint8_t *data, int64_t len, char *out_hex65);

// SIMD (NEON / SSE2 / C11) 8x8 window SSIM block-row evaluator for [r0, r1).
// Stores each block-row's f64 SSIM sum at offset (by * 16 + 8) inside row_res_stride16.
XUM_EXPORT int64_t xum_port_ssim_8x8_rows(const uint8_t *ref_y, const uint8_t *dist_y,
                                          int64_t w, int64_t r0, int64_t r1,
                                          uint8_t *row_res_stride16);

// Cross-platform host capture device enumeration & RGBA frame capture (Linux V4L2/X11/ALSA, Windows GDI/dshow).
XUM_EXPORT int64_t xum_portable_list_capture_devices(const char *backend, char *buf, int64_t buf_cap);
XUM_EXPORT int64_t xum_portable_capture_frame_rgba(const char *backend, const char *device,
                                                   int64_t crop_x, int64_t crop_y,
                                                   int64_t crop_w, int64_t crop_h,
                                                   uint8_t *out_rgba, int64_t dst_w, int64_t dst_h);

// Reusable in-memory Baseline 4:2:0 JPEG encoder (zero disk I/O, reuses tjCompress handle).
XUM_EXPORT void   *xum_port_jpeg_enc_create(void);
XUM_EXPORT int64_t xum_port_jpeg_enc_rgba(void *handle, const uint8_t *rgba,
                                            int64_t w, int64_t h, int64_t quality,
                                            uint8_t *dst, int64_t dst_cap);
XUM_EXPORT int64_t xum_port_jpeg_enc_rgba_422(void *handle, const uint8_t *rgba,
                                                int64_t w, int64_t h, int64_t quality,
                                                uint8_t *dst, int64_t dst_cap);
XUM_EXPORT int64_t xum_port_jpeg_enc_rgb24(void *handle, const uint8_t *rgb,
                                             int64_t w, int64_t h, int64_t quality,
                                             uint8_t *dst, int64_t dst_cap);
XUM_EXPORT void    xum_port_jpeg_enc_destroy(void *handle);

#endif
