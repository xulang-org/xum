// Modular 100% Zero-Copy Apple Metal GPU Optical-Flow & Motion Engine (`xum_metal_motion.m`):
//   Powers three 100% zero-copy VideoToolbox NV12 -> Metal GPU -> VideoToolbox pipelines:
//     - Mode 0: `xum fps --mode nearest`  (zero-copy cadence conform)
//     - Mode 1: `xum fps --mode blend`    (zero-copy NV12 temporal frame blending)
//     - Mode 2: `xum fps --mode flow`     (2-level coarse-to-fine bidirectional GPU optical flow
//                                          + parabolic sub-pixel + 3x3 FB-consistency smoothing
//                                          + occlusion-aware bidirectional motion-compensated warp!)
//     - Mode 3: `xum animate` & `xum stabilize` Pass 2 (zero-copy affine zoom/pan + smoothstep black fade)

#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import <VideoToolbox/VideoToolbox.h>
#import <CoreMedia/CoreMedia.h>
#import <CoreVideo/CoreVideo.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define XUM_CODEC_H264   1
#define XUM_CODEC_HEVC   2
#define XUM_CODEC_PRORES 6
#define XUM_FLOW_RING    4

// Shared helpers from xum_apple_media.m (unified MTLBinaryArchive cache!)
extern CMVideoFormatDescriptionRef make_format_desc(int32_t codec, int32_t w, int32_t h,
                                                    const uint8_t *extradata, int32_t extradata_len);
extern id<MTLComputePipelineState> xum_compile_cached_pso(id<MTLDevice> dev, const char *msl_src,
                                                          int64_t msl_len, const char *fn_name,
                                                          char *err_buf, int64_t err_cap);

typedef struct {
    int64_t offset;
    int64_t size;
    int64_t pts;
    int64_t dts;
    int64_t duration;
    int64_t is_key;
} XumMotSample;

typedef struct {
    CVPixelBufferRef pb;
    uint8_t *luma160;
    int64_t pts;
    int64_t duration;
} XumMotFrame;

typedef struct {
    uint32_t w, h;
    uint32_t fw, fh;
    uint32_t mode;      // 0=nearest, 1=blend, 2=flow, 3=affine+fade
    uint32_t has_prev;
    float    frac;      // [0..1] interpolation weight from prev -> curr
    float    scale;     // affine zoom (>= 1.0)
    float    pan_x;     // normalized pan X
    float    pan_y;     // normalized pan Y
    float    fade_black;// [0..1] cinema fade to pure black
    float    step_sc;   // resolution-scaled flow search multiplier
} XumMotUni;

static const char *XUM_MOTION_MSL =
"#include <metal_stdlib>\n"
"using namespace metal;\n"
"struct MotUni {\n"
"    uint w, h, fw, fh;\n"
"    uint mode, has_prev;\n"
"    float frac, scale, pan_x, pan_y, fade_black, step_sc;\n"
"};\n"
"static inline float3 m_sample_nv12(texture2d<float, access::sample> tY,\n"
"                                   texture2d<float, access::sample> tUV,\n"
"                                   sampler samp, float2 uv, bool is2020) {\n"
"    uv = clamp(uv, 0.0f, 1.0f);\n"
"    float fy = (tY.sample(samp, uv).r - (16.0f / 255.0f)) * (255.0f / 219.0f);\n"
"    float2 c = tUV.sample(samp, uv).rg;\n"
"    float cb = (c.x - (128.0f / 255.0f)) * (255.0f / 224.0f);\n"
"    float cr = (c.y - (128.0f / 255.0f)) * (255.0f / 224.0f);\n"
"    if (is2020) {\n"
"        return clamp(float3(fy + 1.474600f * cr,\n"
"                            fy - 0.164553f * cb - 0.571353f * cr,\n"
"                            fy + 1.881400f * cb), 0.0f, 1.0f);\n"
"    }\n"
"    return clamp(float3(fy + 1.574800f * cr,\n"
"                        fy - 0.187324f * cb - 0.468124f * cr,\n"
"                        fy + 1.855600f * cb), 0.0f, 1.0f);\n"
"}\n"
"static inline float3 m_rgb_to_nv12(float3 rgb, bool is2020) {\n"
"    rgb = clamp(rgb, 0.0f, 1.0f);\n"
"    float y, cb, cr;\n"
"    if (is2020) {\n"
"        y  =  0.262700f * rgb.r + 0.678000f * rgb.g + 0.059300f * rgb.b;\n"
"        cb = -0.139630f * rgb.r - 0.360370f * rgb.g + 0.500000f * rgb.b;\n"
"        cr =  0.500000f * rgb.r - 0.459786f * rgb.g - 0.040214f * rgb.b;\n"
"    } else {\n"
"        y  =  0.212600f * rgb.r + 0.715200f * rgb.g + 0.072200f * rgb.b;\n"
"        cb = -0.114572f * rgb.r - 0.385428f * rgb.g + 0.500000f * rgb.b;\n"
"        cr =  0.500000f * rgb.r - 0.454153f * rgb.g - 0.045847f * rgb.b;\n"
"    }\n"
"    return float3(y * (219.0f / 255.0f) + (16.0f / 255.0f),\n"
"                  cb * (224.0f / 255.0f) + (128.0f / 255.0f),\n"
"                  cr * (224.0f / 255.0f) + (128.0f / 255.0f));\n"
"}\n"
"// Kernel 0: True 4x Box-Filtered Low-Pass Pyramid Builder (16-pixel hardware bilinear average per texel!)\n"
"// Eliminates high-frequency aliasing during coarse +-40*sc..+-100*sc optical flow search.\n"
"kernel void xum_pyr_down4_kernel(\n"
"    texture2d<float, access::sample> srcY [[texture(0)]],\n"
"    texture2d<float, access::write>  dstP [[texture(1)]],\n"
"    uint2 gid [[thread_position_in_grid]]) {\n"
"    uint pw = dstP.get_width(), ph = dstP.get_height();\n"
"    if (gid.x >= pw || gid.y >= ph) return;\n"
"    constexpr sampler samp(coord::normalized, address::clamp_to_edge, filter::linear);\n"
"    float2 cell = 1.0f / float2(float(pw), float(ph));\n"
"    float2 base = (float2(gid) + 0.5f) * cell;\n"
"    // 4 bilinear taps inside the 4x4 footprint = exact 16-pixel low-pass box filter!\n"
"    float a = srcY.sample(samp, base + float2(-0.25f, -0.25f) * cell).r;\n"
"    float b = srcY.sample(samp, base + float2( 0.25f, -0.25f) * cell).r;\n"
"    float c = srcY.sample(samp, base + float2(-0.25f,  0.25f) * cell).r;\n"
"    float d = srcY.sample(samp, base + float2( 0.25f,  0.25f) * cell).r;\n"
"    dstP.write(float4((a + b + c + d) * 0.25f, 0.0f, 0.0f, 1.0f), gid);\n"
"}\n"
"// Fast 3x3 patch SAD (9 taps) on 4x low-pass pyramid (covers smooth 12x12..16x16 source support with 0 aliasing!)\n"
"static inline float patch_sad3(texture2d<float, access::sample> tA,\n"
"                               texture2d<float, access::sample> tB,\n"
"                               sampler samp, float2 uvA, float2 delta, float2 invSz, float pstep) {\n"
"    float acc = 0.0f;\n"
"    for (int py = -1; py <= 1; ++py) {\n"
"        float oy = float(py) * pstep * invSz.y;\n"
"        for (int px = -1; px <= 1; ++px) {\n"
"            float ox = float(px) * pstep * invSz.x;\n"
"            float2 p0 = clamp(uvA + float2(ox, oy), 0.0f, 1.0f);\n"
"            float2 p1 = clamp(p0 + delta, 0.0f, 1.0f);\n"
"            acc += abs(tA.sample(samp, p0).r - tB.sample(samp, p1).r);\n"
"        }\n"
"    }\n"
"    return acc;\n"
"}\n"
"// Fine 5x5 patch SAD (25 taps) for Level-1/Level-0 full-res refinement & sub-pixel parabolic fit\n"
"static inline float patch_sad5(texture2d<float, access::sample> tA,\n"
"                               texture2d<float, access::sample> tB,\n"
"                               sampler samp, float2 uvA, float2 delta, float2 invSz, float pstep) {\n"
"    float acc = 0.0f;\n"
"    for (int py = -2; py <= 2; ++py) {\n"
"        float oy = float(py) * pstep * invSz.y;\n"
"        for (int px = -2; px <= 2; ++px) {\n"
"            float ox = float(px) * pstep * invSz.x;\n"
"            float2 p0 = clamp(uvA + float2(ox, oy), 0.0f, 1.0f);\n"
"            float2 p1 = clamp(p0 + delta, 0.0f, 1.0f);\n"
"            acc += abs(tA.sample(samp, p0).r - tB.sample(samp, p1).r);\n"
"        }\n"
"    }\n"
"    return acc;\n"
"}\n"
"// True 3-Level Gaussian Pyramid Block Matcher (L2 on 4x low-pass pyr +-40*sc -> L1 full-res +-4*sc -> L0 +-2*sc + parabolic)\n"
"static inline float2 match_dir(texture2d<float, access::sample> pA,\n"
"                               texture2d<float, access::sample> pB,\n"
"                               texture2d<float, access::sample> tA,\n"
"                               texture2d<float, access::sample> tB,\n"
"                               sampler samp, float2 uv, float2 invSz, float sc) {\n"
"    // Level 2 (Coarse on 4x box-filtered pyramid): step=4*sc, +-40*sc H x +-24*sc V (L1-cache resident, 0 aliasing!)\n"
"    float c2 = 4.0f * sc;\n"
"    float p2 = 4.0f * sc;\n"
"    float2 b2 = float2(0.0f);\n"
"    float cost2 = patch_sad3(pA, pB, samp, uv, float2(0.0f), invSz, p2);\n"
"    for (int dy = -6; dy <= 6; ++dy) {\n"
"        for (int dx = -10; dx <= 10; ++dx) {\n"
"            if (dx == 0 && dy == 0) continue;\n"
"            float2 dpx = float2(float(dx), float(dy)) * c2;\n"
"            float cost = patch_sad3(pA, pB, samp, uv, dpx * invSz, invSz, p2)\n"
"                       + 0.00035f * (abs(float(dx)) + abs(float(dy)));\n"
"            if (cost < cost2) { cost2 = cost; b2 = dpx; }\n"
"        }\n"
"    }\n"
"    // Level 1 (Medium on full-res): +-4*sc around Level-2 winner (step 2*sc, full 5x5 patch)\n"
"    float c1 = 2.0f * sc;\n"
"    float p1 = 2.5f * sc;\n"
"    float2 b1 = b2;\n"
"    float cost1 = patch_sad5(tA, tB, samp, uv, b1 * invSz, invSz, p1);\n"
"    for (int dy = -2; dy <= 2; ++dy) {\n"
"        for (int dx = -2; dx <= 2; ++dx) {\n"
"            if (dx == 0 && dy == 0) continue;\n"
"            float2 dpx = b2 + float2(float(dx), float(dy)) * c1;\n"
"            float cost = patch_sad5(tA, tB, samp, uv, dpx * invSz, invSz, p1)\n"
"                       + 0.00018f * length(dpx) / max(1.0f, sc);\n"
"            if (cost < cost1) { cost1 = cost; b1 = dpx; }\n"
"        }\n"
"    }\n"
"    // Level 0 (Fine on full-res): +-2*sc around Level-1 winner (step 1*sc, full 5x5 patch)\n"
"    float c0 = 1.0f * sc;\n"
"    float p0 = 2.0f * sc;\n"
"    float2 f_best = b1;\n"
"    float f_cost = patch_sad5(tA, tB, samp, uv, f_best * invSz, invSz, p0);\n"
"    for (int dy = -2; dy <= 2; ++dy) {\n"
"        for (int dx = -2; dx <= 2; ++dx) {\n"
"            if (dx == 0 && dy == 0) continue;\n"
"            float2 dpx = b1 + float2(float(dx), float(dy)) * c0;\n"
"            float cost = patch_sad5(tA, tB, samp, uv, dpx * invSz, invSz, p0)\n"
"                       + 0.00015f * length(dpx) / max(1.0f, sc);\n"
"            if (cost < f_cost) { f_cost = cost; f_best = dpx; }\n"
"        }\n"
"    }\n"
"    // Parabolic sub-pixel interpolation along X and Y\n"
"    float cl = patch_sad5(tA, tB, samp, uv, (f_best + float2(-c0, 0.0f)) * invSz, invSz, p0);\n"
"    float cr = patch_sad5(tA, tB, samp, uv, (f_best + float2( c0, 0.0f)) * invSz, invSz, p0);\n"
"    float cu = patch_sad5(tA, tB, samp, uv, (f_best + float2(0.0f, -c0)) * invSz, invSz, p0);\n"
"    float cd = patch_sad5(tA, tB, samp, uv, (f_best + float2(0.0f,  c0)) * invSz, invSz, p0);\n"
"    float dx_sub = 0.0f, dy_sub = 0.0f;\n"
"    float den_x = cl - 2.0f * f_cost + cr;\n"
"    if (den_x > 1e-4f) dx_sub = clamp(0.5f * (cl - cr) / den_x, -0.5f, 0.5f) * c0;\n"
"    float den_y = cu - 2.0f * f_cost + cd;\n"
"    if (den_y > 1e-4f) dy_sub = clamp(0.5f * (cu - cd) / den_y, -0.5f, 0.5f) * c0;\n"
"    return (f_best + float2(dx_sub, dy_sub)) * invSz;\n"
"}\n"
"// Kernel 1: Dense 8x8 Bidirectional 3-Level Gaussian Pyramid Optical Flow -> RGBA16F (fwd.xy, bwd.xy)\n"
"kernel void xum_flow_est_kernel(\n"
"    texture2d<float, access::sample> prevY    [[texture(0)]],\n"
"    texture2d<float, access::sample> currY    [[texture(1)]],\n"
"    texture2d<float, access::sample> pyrPrev  [[texture(2)]],\n"
"    texture2d<float, access::sample> pyrCurr  [[texture(3)]],\n"
"    texture2d<float, access::write>  flowOut  [[texture(4)]],\n"
"    constant MotUni &u [[buffer(0)]],\n"
"    uint2 gid [[thread_position_in_grid]]) {\n"
"    if (gid.x >= u.fw || gid.y >= u.fh) return;\n"
"    constexpr sampler samp(coord::normalized, address::clamp_to_edge, filter::linear);\n"
"    float2 invSz = 1.0f / float2(max(1u, u.w), max(1u, u.h));\n"
"    float2 uv = (float2(gid) + 0.5f) / float2(float(u.fw), float(u.fh));\n"
"    float2 fwd = match_dir(pyrPrev, pyrCurr, prevY, currY, samp, uv, invSz, u.step_sc);\n"
"    float2 bwd = match_dir(pyrCurr, pyrPrev, currY, prevY, samp, uv, invSz, u.step_sc);\n"
"    flowOut.write(float4(fwd.x, fwd.y, bwd.x, bwd.y), gid);\n"
"}\n"
"// Kernel 2: 5x5 FB-Consistency-Weighted Bilateral Vector Field Smoothing (kills occlusion outliers on 8x8 grid)\n"
"kernel void xum_flow_smooth_kernel(\n"
"    texture2d<float, access::read>  flowIn  [[texture(0)]],\n"
"    texture2d<float, access::write> flowOut [[texture(1)]],\n"
"    constant MotUni &u [[buffer(0)]],\n"
"    uint2 gid [[thread_position_in_grid]]) {\n"
"    if (gid.x >= u.fw || gid.y >= u.fh) return;\n"
"    float4 c = flowIn.read(gid);\n"
"    float4 acc = float4(0.0f);\n"
"    float wsum = 0.0f;\n"
"    for (int dy = -2; dy <= 2; ++dy) {\n"
"        int ny = clamp(int(gid.y) + dy, 0, int(u.fh) - 1);\n"
"        for (int dx = -2; dx <= 2; ++dx) {\n"
"            int nx = clamp(int(gid.x) + dx, 0, int(u.fw) - 1);\n"
"            float4 v = flowIn.read(uint2(nx, ny));\n"
"            float fb_err = length(v.xy + v.zw) * float(u.w);\n"
"            float consistency_w = exp(-fb_err * 0.22f);\n"
"            float spatial_w = exp(-float(dx * dx + dy * dy) * 0.28f);\n"
"            float diff_w = exp(-length(v.xy - c.xy) * float(u.w) * 0.14f);\n"
"            float w = spatial_w * (0.20f + 0.80f * consistency_w) * (0.30f + 0.70f * diff_w);\n"
"            acc += v * w;\n"
"            wsum += w;\n"
"        }\n"
"    }\n"
"    flowOut.write(acc / max(wsum, 1e-4f), gid);\n"
"}\n"
"static inline float3 eval_mot_px(uint px, uint py,\n"
"                                 texture2d<float, access::sample> prevY,\n"
"                                 texture2d<float, access::sample> prevUV,\n"
"                                 texture2d<float, access::sample> currY,\n"
"                                 texture2d<float, access::sample> currUV,\n"
"                                 texture2d<float, access::sample> flowTex,\n"
"                                 sampler samp, constant MotUni &u) {\n"
"    float2 uv = (float2(float(px), float(py)) + 0.5f) / float2(float(u.w), float(u.h));\n"
"    bool has_prev = ((u.has_prev & 1u) != 0u);\n"
"    bool src2020  = ((u.has_prev & 2u) != 0u);\n"
"    bool dst2020  = ((u.has_prev & 4u) != 0u);\n"
"    float3 rgb;\n"
"    if (u.mode == 3u || u.mode == 4u) {\n"
"        // Mode 3: 2-DoF Affine Zoom+Pan + Fade (`animate`); Mode 4: 3-DoF Zoom+Pan+Roll (`stabilize`, roll_rad=u.frac)\n"
"        float sc = max(0.25f, u.scale);\n"
"        float2 d = uv - 0.5f;\n"
"        if (u.mode == 4u && abs(u.frac) > 1e-5f) {\n"
"            float ar = float(u.w) / max(1.0f, float(u.h));\n"
"            float ca = cos(u.frac), sa = sin(u.frac);\n"
"            float2 da = float2(d.x * ar, d.y);\n"
"            float2 dr = float2(da.x * ca - da.y * sa, da.x * sa + da.y * ca);\n"
"            d = float2(dr.x / ar, dr.y);\n"
"        }\n"
"        float2 suv = d / sc + 0.5f + float2(u.pan_x, u.pan_y);\n"
"        rgb = m_sample_nv12(currY, currUV, samp, suv, src2020);\n"
"        rgb *= (1.0f - clamp(u.fade_black, 0.0f, 1.0f));\n"
"    } else if (!has_prev || u.mode == 0u) {\n"
"        // Mode 0: Nearest / direct zero-copy pass-through\n"
"        if (has_prev && u.frac < 0.5f) rgb = m_sample_nv12(prevY, prevUV, samp, uv, src2020);\n"
"        else rgb = m_sample_nv12(currY, currUV, samp, uv, src2020);\n"
"    } else if (u.mode == 1u) {\n"
"        // Mode 1: Zero-Copy NV12/P010 Linear Temporal Blend\n"
"        float3 a = m_sample_nv12(prevY, prevUV, samp, uv, src2020);\n"
"        float3 b = m_sample_nv12(currY, currUV, samp, uv, src2020);\n"
"        rgb = mix(a, b, clamp(u.frac, 0.0f, 1.0f));\n"
"    } else {\n"
"        // Mode 2: Bidirectional Motion-Compensated Optical-Flow Interpolation!\n"
"        float t = clamp(u.frac, 0.0f, 1.0f);\n"
"        float4 fl = flowTex.sample(samp, uv);\n"
"        float2 mv_f = fl.xy;\n"
"        float2 mv_b = fl.zw;\n"
"        float2 mv = 0.5f * (mv_f - mv_b);\n"
"        float fb_err = length(mv_f + mv_b) * float(u.w);\n"
"        float2 uv0 = uv - t * mv;\n"
"        float2 uv1 = uv + (1.0f - t) * mv;\n"
"        float3 r0 = m_sample_nv12(prevY, prevUV, samp, uv0, src2020);\n"
"        float3 r1 = m_sample_nv12(currY, currUV, samp, uv1, src2020);\n"
"        float cdiff = length(r0 - r1);\n"
"        float occ = smoothstep(3.5f, 12.0f, fb_err) * smoothstep(0.18f, 0.55f, cdiff);\n"
"        float3 flow_rgb = mix(r0, r1, t);\n"
"        if (occ > 0.01f) {\n"
"            float3 lin_rgb = mix(m_sample_nv12(prevY, prevUV, samp, uv, src2020), m_sample_nv12(currY, currUV, samp, uv, src2020), t);\n"
"            rgb = mix(flow_rgb, lin_rgb, occ * 0.55f);\n"
"        } else {\n"
"            rgb = flow_rgb;\n"
"        }\n"
"    }\n"
"    return m_rgb_to_nv12(rgb, dst2020);\n"
"}\n"
"// Kernel 3: Unified 100% Zero-Copy NV12 Output Kernel (2x2 luma + averaged chroma)\n"
"kernel void xum_motion_render_nv12(\n"
"    texture2d<float, access::sample> prevY   [[texture(0)]],\n"
"    texture2d<float, access::sample> prevUV  [[texture(1)]],\n"
"    texture2d<float, access::sample> currY   [[texture(2)]],\n"
"    texture2d<float, access::sample> currUV  [[texture(3)]],\n"
"    texture2d<float, access::sample> flowTex [[texture(4)]],\n"
"    texture2d<float, access::write>  dstY    [[texture(5)]],\n"
"    texture2d<float, access::write>  dstUV   [[texture(6)]],\n"
"    constant MotUni &u [[buffer(0)]],\n"
"    uint2 gid [[thread_position_in_grid]]) {\n"
"    uint x0 = gid.x * 2u, y0 = gid.y * 2u;\n"
"    if (x0 >= u.w || y0 >= u.h) return;\n"
"    constexpr sampler samp(coord::normalized, address::clamp_to_edge, filter::linear);\n"
"    uint x1 = min(x0 + 1u, u.w - 1u), y1 = min(y0 + 1u, u.h - 1u);\n"
"    float3 p00 = eval_mot_px(x0, y0, prevY, prevUV, currY, currUV, flowTex, samp, u);\n"
"    float3 p10 = eval_mot_px(x1, y0, prevY, prevUV, currY, currUV, flowTex, samp, u);\n"
"    float3 p01 = eval_mot_px(x0, y1, prevY, prevUV, currY, currUV, flowTex, samp, u);\n"
"    float3 p11 = eval_mot_px(x1, y1, prevY, prevUV, currY, currUV, flowTex, samp, u);\n"
"    dstY.write(float4(p00.x, 0.0f, 0.0f, 1.0f), uint2(x0, y0));\n"
"    if (x0 + 1u < u.w) dstY.write(float4(p10.x, 0.0f, 0.0f, 1.0f), uint2(x1, y0));\n"
"    if (y0 + 1u < u.h) dstY.write(float4(p01.x, 0.0f, 0.0f, 1.0f), uint2(x0, y1));\n"
"    if (x0 + 1u < u.w && y0 + 1u < u.h) dstY.write(float4(p11.x, 0.0f, 0.0f, 1.0f), uint2(x1, y1));\n"
"    float2 avg = (p00.yz + p10.yz + p01.yz + p11.yz) * 0.25f;\n"
"    dstUV.write(float4(avg.x, avg.y, 0.0f, 1.0f), gid);\n"
"}\n"
"// Kernel 4: 100% Zero-Copy Metal GPU 160x90 Anti-Aliased Luma Downsampler (stabilize Pass 1!)\n"
"kernel void xum_luma160_kernel(\n"
"    texture2d<float, access::sample> srcY [[texture(0)]],\n"
"    device uchar *outLuma [[buffer(0)]],\n"
"    uint2 gid [[thread_position_in_grid]]) {\n"
"    if (gid.x >= 160u || gid.y >= 90u) return;\n"
"    constexpr sampler samp(coord::normalized, address::clamp_to_edge, filter::linear);\n"
"    float2 cell = float2(1.0f / 160.0f, 1.0f / 90.0f);\n"
"    float2 base = (float2(gid) + 0.5f) * cell;\n"
"    float y0 = srcY.sample(samp, base + float2(-0.25f, -0.25f) * cell).r;\n"
"    float y1 = srcY.sample(samp, base + float2( 0.25f, -0.25f) * cell).r;\n"
"    float y2 = srcY.sample(samp, base + float2(-0.25f,  0.25f) * cell).r;\n"
"    float y3 = srcY.sample(samp, base + float2( 0.25f,  0.25f) * cell).r;\n"
"    float avg = clamp((y0 + y1 + y2 + y3) * 0.25f, 0.0f, 1.0f);\n"
"    outLuma[gid.y * 160u + gid.x] = uchar(avg * 255.0f + 0.5f);\n"
"}\n";

typedef struct {
    int32_t src_codec, dst_codec, w, h, timescale, bitrate_bps, gop;
    float quality;
    uint32_t fw, fh;
    int analysis_only;
    int src_p010;
    int dst_hdr; // 0=SDR BT.709 NV12, 1=HDR10 PQ BT.2020 P010, 2=HLG BT.2020 P010

    // Zero-copy VideoToolbox decoder with PTS reorder queue
    CMVideoFormatDescriptionRef dec_fmt;
    VTDecompressionSessionRef dec_session;
    XumMotFrame *q;
    int q_len, q_cap, reorder_depth, flushed, inflight_held;
    pthread_mutex_t dec_lock;
    pthread_cond_t dec_cond;
    dispatch_semaphore_t dec_sem;

    // Resident 2-frame NV12 IOSurface sliding window + 4-slot flow ring
    CVPixelBufferRef prev_pb;
    CVPixelBufferRef curr_pb;
    int flow_valid;
    int flow_slot;

    // Metal GPU state (cached PSOs)
    id<MTLDevice> mtl_device;
    id<MTLCommandQueue> mtl_queue;
    id<MTLComputePipelineState> pso_pyr_down4;
    id<MTLComputePipelineState> pso_flow_est;
    id<MTLComputePipelineState> pso_flow_smooth;
    id<MTLComputePipelineState> pso_render;
    id<MTLComputePipelineState> pso_luma160;
    id<MTLBuffer> luma_ring[16];
    uint32_t luma_ring_idx;
    int gpu_pending;
    uint32_t pw, ph;
    id<MTLTexture> pyr_prev[XUM_FLOW_RING];
    id<MTLTexture> pyr_curr[XUM_FLOW_RING];
    id<MTLTexture> flow_raw[XUM_FLOW_RING];
    id<MTLTexture> flow_smooth[XUM_FLOW_RING];
    id<MTLTexture> dummy_y, dummy_uv, dummy_flow;
    CVMetalTextureCacheRef tex_cache;
    CVPixelBufferPoolRef dst_pool;

    // VideoToolbox encoder
    VTCompressionSessionRef enc_session;
    dispatch_queue_t enc_serial_q;
    dispatch_semaphore_t in_flight_sem;

    FILE *out_fp;
    int64_t out_offset;
    uint8_t *extradata;
    int32_t extradata_len;
    XumMotSample *samples;
    int64_t sample_count, sample_cap;
    pthread_mutex_t out_lock;

    int64_t frames_rendered;
    int64_t zero_copy_frames;
    int64_t flow_passes;
    int32_t last_err;
} XumMotionPipe;

static void mot_dec_cb(void *refCon, void *sourceFrameRefCon, OSStatus status,
                       VTDecodeInfoFlags infoFlags, CVImageBufferRef imageBuffer,
                       CMTime pts, CMTime duration) {
    (void)sourceFrameRefCon; (void)infoFlags;
    XumMotionPipe *m = (XumMotionPipe *)refCon;
    if (!m) return;
    if (status != noErr || !imageBuffer) {
        pthread_mutex_lock(&m->dec_lock);
        if (m->inflight_held > 0) m->inflight_held--;
        pthread_mutex_unlock(&m->dec_lock);
        dispatch_semaphore_signal(m->dec_sem);
        return;
    }
    CVPixelBufferRef pb = (CVPixelBufferRef)imageBuffer;
    CVPixelBufferRetain(pb);
    int64_t pts_v = CMTIME_IS_VALID(pts) ? pts.value : 0;
    int64_t dur_v = CMTIME_IS_VALID(duration) ? duration.value : 0;

    // Async pipelined GPU 160x90 anti-aliased luma downsample: 0 CPU waitUntilCompleted stalls!
    if (m->analysis_only) {
        @autoreleasepool {
            CVMetalTextureRef yRef = NULL;
            size_t sw = CVPixelBufferGetWidthOfPlane(pb, 0);
            size_t sh = CVPixelBufferGetHeightOfPlane(pb, 0);
            MTLPixelFormat syf = m->src_p010 ? MTLPixelFormatR16Unorm : MTLPixelFormatR8Unorm;
            if (CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, m->tex_cache, pb, NULL,
                                                          syf, sw, sh, 0, &yRef) != kCVReturnSuccess || !yRef) {
                CVPixelBufferRelease(pb);
                pthread_mutex_lock(&m->dec_lock);
                if (m->inflight_held > 0) m->inflight_held--;
                pthread_mutex_unlock(&m->dec_lock);
                dispatch_semaphore_signal(m->dec_sem);
                return;
            }
            uint32_t slot = __sync_fetch_and_add(&m->luma_ring_idx, 1u) & 15u;
            id<MTLBuffer> buf = m->luma_ring[slot];
            pthread_mutex_lock(&m->dec_lock);
            m->gpu_pending++;
            pthread_mutex_unlock(&m->dec_lock);

            id<MTLCommandBuffer> cmd = [m->mtl_queue commandBuffer];
            id<MTLComputeCommandEncoder> enc = [cmd computeCommandEncoder];
            [enc setComputePipelineState:m->pso_luma160];
            [enc setTexture:CVMetalTextureGetTexture(yRef) atIndex:0];
            [enc setBuffer:buf offset:0 atIndex:0];
            [enc dispatchThreads:MTLSizeMake(160, 90, 1) threadsPerThreadgroup:MTLSizeMake(16, 16, 1)];
            [enc endEncoding];
            [cmd addCompletedHandler:^(id<MTLCommandBuffer> cb) {
                uint8_t *lp = NULL;
                if (cb.status == MTLCommandBufferStatusCompleted) {
                    lp = (uint8_t *)malloc(160 * 90);
                    if (lp) memcpy(lp, [buf contents], 160 * 90);
                }
                CFRelease(yRef);
                CVPixelBufferRelease(pb);
                pthread_mutex_lock(&m->dec_lock);
                if (lp) {
                    if (m->q_len >= m->q_cap) {
                        int ncap = (m->q_cap == 0) ? 32 : (m->q_cap * 2);
                        XumMotFrame *nq = (XumMotFrame *)realloc(m->q, (size_t)ncap * sizeof(XumMotFrame));
                        if (nq) { m->q = nq; m->q_cap = ncap; }
                    }
                    if (m->q_len < m->q_cap) {
                        m->q[m->q_len++] = (XumMotFrame){ .pb = NULL, .luma160 = lp, .pts = pts_v, .duration = dur_v };
                    } else {
                        free(lp);
                        if (m->inflight_held > 0) m->inflight_held--;
                        dispatch_semaphore_signal(m->dec_sem);
                    }
                } else {
                    if (m->inflight_held > 0) m->inflight_held--;
                    dispatch_semaphore_signal(m->dec_sem);
                }
                m->gpu_pending--;
                pthread_cond_broadcast(&m->dec_cond);
                pthread_mutex_unlock(&m->dec_lock);
            }];
            [cmd commit];
        }
        return;
    }

    pthread_mutex_lock(&m->dec_lock);
    if (m->q_len >= m->q_cap) {
        int ncap = (m->q_cap == 0) ? 32 : (m->q_cap * 2);
        XumMotFrame *nq = (XumMotFrame *)realloc(m->q, (size_t)ncap * sizeof(XumMotFrame));
        if (nq) { m->q = nq; m->q_cap = ncap; }
    }
    if (m->q_len < m->q_cap) {
        m->q[m->q_len++] = (XumMotFrame){ .pb = pb, .luma160 = NULL, .pts = pts_v, .duration = dur_v };
        pthread_cond_signal(&m->dec_cond);
    } else {
        CVPixelBufferRelease(pb);
        if (m->inflight_held > 0) m->inflight_held--;
        dispatch_semaphore_signal(m->dec_sem);
    }
    pthread_mutex_unlock(&m->dec_lock);
}

static CVPixelBufferRef mot_dec_pop(XumMotionPipe *m) {
    pthread_mutex_lock(&m->dec_lock);
    while (1) {
        if (m->q_len > m->reorder_depth || (m->flushed && m->q_len > 0)) {
            int best = 0;
            for (int i = 1; i < m->q_len; i++) {
                if (m->q[i].pts < m->q[best].pts) best = i;
            }
            CVPixelBufferRef pb = m->q[best].pb;
            for (int i = best; i + 1 < m->q_len; i++) m->q[i] = m->q[i + 1];
            m->q_len--;
            if (m->inflight_held > 0) m->inflight_held--;
            pthread_mutex_unlock(&m->dec_lock);
            dispatch_semaphore_signal(m->dec_sem);
            return pb;
        }
        if (m->flushed && m->q_len == 0) {
            pthread_mutex_unlock(&m->dec_lock);
            return NULL;
        }
        pthread_cond_wait(&m->dec_cond, &m->dec_lock);
    }
}

static void mot_enc_cb(void *refCon, void *sourceFrameRefCon, OSStatus status,
                       VTEncodeInfoFlags infoFlags, CMSampleBufferRef sbuf) {
    (void)sourceFrameRefCon; (void)infoFlags;
    XumMotionPipe *m = (XumMotionPipe *)refCon;
    if (!m || status != noErr || !sbuf) {
        if (m && status != noErr) m->last_err = (int32_t)status;
        return;
    }
    if (!CMSampleBufferDataIsReady(sbuf)) return;
    CMBlockBufferRef bb = CMSampleBufferGetDataBuffer(sbuf);
    if (!bb) return;
    size_t total_len = CMBlockBufferGetDataLength(bb);
    if (total_len == 0) return;

    int is_key = 1;
    CFArrayRef atts = CMSampleBufferGetSampleAttachmentsArray(sbuf, false);
    if (atts && CFArrayGetCount(atts) > 0) {
        CFDictionaryRef d = (CFDictionaryRef)CFArrayGetValueAtIndex(atts, 0);
        if (d) {
            CFBooleanRef not_sync = (CFBooleanRef)CFDictionaryGetValue(d, kCMSampleAttachmentKey_NotSync);
            if (not_sync && CFBooleanGetValue(not_sync)) is_key = 0;
        }
    }

    pthread_mutex_lock(&m->out_lock);
    if (!m->extradata && m->dst_codec != XUM_CODEC_PRORES) {
        CMFormatDescriptionRef fd = CMSampleBufferGetFormatDescription(sbuf);
        if (fd) {
            CFDictionaryRef exts = (CFDictionaryRef)CMFormatDescriptionGetExtension(
                fd, kCMFormatDescriptionExtension_SampleDescriptionExtensionAtoms);
            if (exts) {
                CFStringRef key = (m->dst_codec == XUM_CODEC_HEVC) ? CFSTR("hvcC") : CFSTR("avcC");
                CFDataRef cfg = (CFDataRef)CFDictionaryGetValue(exts, key);
                if (cfg) {
                    CFIndex clen = CFDataGetLength(cfg);
                    m->extradata = (uint8_t *)malloc((size_t)clen);
                    if (m->extradata) {
                        memcpy(m->extradata, CFDataGetBytePtr(cfg), (size_t)clen);
                        m->extradata_len = (int32_t)clen;
                    }
                }
            }
        }
    }

    uint8_t *tmp = (uint8_t *)malloc(total_len);
    if (tmp && CMBlockBufferCopyDataBytes(bb, 0, total_len, tmp) == kCMBlockBufferNoErr) {
        int64_t off = m->out_offset;
        if (m->out_fp && fwrite(tmp, 1, total_len, m->out_fp) == total_len) {
            m->out_offset += (int64_t)total_len;
            CMTime pts = CMSampleBufferGetPresentationTimeStamp(sbuf);
            CMTime dts = CMSampleBufferGetDecodeTimeStamp(sbuf);
            CMTime dur = CMSampleBufferGetDuration(sbuf);
            int64_t pts_v = CMTIME_IS_VALID(pts) ? pts.value : 0;
            int64_t dts_v = CMTIME_IS_VALID(dts) ? dts.value : pts_v;
            int64_t dur_v = CMTIME_IS_VALID(dur) ? dur.value : 0;
            if (m->sample_count >= m->sample_cap) {
                int64_t ncap = (m->sample_cap == 0) ? 256 : (m->sample_cap * 2);
                XumMotSample *ns = (XumMotSample *)realloc(m->samples, (size_t)ncap * sizeof(XumMotSample));
                if (ns) { m->samples = ns; m->sample_cap = ncap; }
            }
            if (m->sample_count < m->sample_cap) {
                m->samples[m->sample_count++] = (XumMotSample){
                    .offset = off, .size = (int64_t)total_len,
                    .pts = pts_v, .dts = dts_v, .duration = dur_v, .is_key = is_key
                };
            }
        }
    }
    free(tmp);
    pthread_mutex_unlock(&m->out_lock);
}

static id<MTLTexture> mot_make_dummy_tex(id<MTLDevice> dev, MTLPixelFormat fmt, uint32_t w, uint32_t h) {
    MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:fmt width:w height:h mipmapped:NO];
    td.usage = MTLTextureUsageShaderRead | MTLTextureUsageShaderWrite;
    td.storageMode = MTLStorageModeShared;
    id<MTLTexture> t = [dev newTextureWithDescriptor:td];
    if (w == 1 && h == 1) {
        uint8_t z[8] = {16, 128, 128, 0, 0, 0, 0, 0};
        [t replaceRegion:MTLRegionMake2D(0, 0, 1, 1) mipmapLevel:0 withBytes:z bytesPerRow:8];
    }
    return t;
}

void *xum_mot_create(int64_t src_codec, int64_t dst_codec, int64_t w, int64_t h,
                     const uint8_t *ed, int64_t ed_len, int64_t has_bf,
                     int64_t timescale, int64_t bitrate_bps, int64_t gop,
                     double quality, const char *out_path) {
    @autoreleasepool {
        if (w <= 0 || h <= 0) return NULL;
        int analysis_only = (!out_path || out_path[0] == '\0') ? 1 : 0;
        id<MTLDevice> dev = MTLCreateSystemDefaultDevice();
        if (!dev) return NULL;
        XumMotionPipe *m = (XumMotionPipe *)calloc(1, sizeof(XumMotionPipe));
        if (!m) return NULL;
        m->src_p010 = (int)((src_codec >> 8) & 1);
        m->dst_hdr = (int)((dst_codec >> 8) & 3);
        m->src_codec = (int32_t)(src_codec & 0xFF);
        m->dst_codec = (int32_t)(dst_codec & 0xFF);
        m->w = (int32_t)w;
        m->h = (int32_t)h;
        m->timescale = (timescale > 0) ? (int32_t)timescale : 30000;
        m->bitrate_bps = (int32_t)bitrate_bps;
        m->gop = (gop > 0) ? (int32_t)gop : 60;
        m->quality = (float)quality;
        m->analysis_only = analysis_only;
        // Dense 8x8 block optical flow grid (4x denser than M31's 16x16 grid!)
        m->fw = (uint32_t)((w + 7) / 8);
        m->fh = (uint32_t)((h + 7) / 8);
        if (m->fw < 8) m->fw = 8;
        if (m->fh < 8) m->fh = 8;
        pthread_mutex_init(&m->dec_lock, NULL);
        pthread_cond_init(&m->dec_cond, NULL);
        pthread_mutex_init(&m->out_lock, NULL);
        m->dec_sem = dispatch_semaphore_create(16);
        m->reorder_depth = has_bf ? 5 : 0;

        if (!analysis_only) {
            m->out_fp = fopen(out_path, "wb");
            if (!m->out_fp) { free(m); return NULL; }
        }

        m->dec_fmt = make_format_desc(m->src_codec, m->w, m->h, ed, (int32_t)ed_len);
        if (!m->dec_fmt) { if (m->out_fp) fclose(m->out_fp); free(m); return NULL; }
        OSType src_cv_fmt = m->src_p010 ? kCVPixelFormatType_420YpCbCr10BiPlanarVideoRange
                                        : kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange;
        NSDictionary *dspec = @{ (__bridge NSString *)kVTVideoDecoderSpecification_EnableHardwareAcceleratedVideoDecoder : @YES };
        NSDictionary *ddst = @{
            (__bridge NSString *)kCVPixelBufferPixelFormatTypeKey : @(src_cv_fmt),
            (__bridge NSString *)kCVPixelBufferIOSurfacePropertiesKey : @{},
            (__bridge NSString *)kCVPixelBufferMetalCompatibilityKey : @YES
        };
        VTDecompressionOutputCallbackRecord dcb = { mot_dec_cb, m };
        if (VTDecompressionSessionCreate(kCFAllocatorDefault, m->dec_fmt, (__bridge CFDictionaryRef)dspec,
                                         (__bridge CFDictionaryRef)ddst, &dcb, &m->dec_session) != noErr || !m->dec_session) {
            CFRelease(m->dec_fmt); if (m->out_fp) fclose(m->out_fp); free(m); return NULL;
        }
        VTSessionSetProperty(m->dec_session, kVTDecompressionPropertyKey_RealTime, kCFBooleanFalse);

        m->mtl_device = dev;
        m->mtl_queue = [dev newCommandQueue];
        int64_t msl_len = (int64_t)strlen(XUM_MOTION_MSL);
        char err_buf[256] = {0};

        if (CVMetalTextureCacheCreate(kCFAllocatorDefault, NULL, dev, NULL, &m->tex_cache) != kCVReturnSuccess) {
            VTDecompressionSessionInvalidate(m->dec_session); CFRelease(m->dec_session);
            CFRelease(m->dec_fmt); if (m->out_fp) fclose(m->out_fp); free(m); return NULL;
        }

        if (analysis_only) {
            m->pso_luma160 = xum_compile_cached_pso(dev, XUM_MOTION_MSL, msl_len, "xum_luma160_kernel", err_buf, sizeof(err_buf));
            int ok_ring = (m->pso_luma160 != nil) ? 1 : 0;
            for (int i = 0; i < 16 && ok_ring; i++) {
                m->luma_ring[i] = [dev newBufferWithLength:(160 * 90) options:MTLResourceStorageModeShared];
                if (!m->luma_ring[i]) ok_ring = 0;
            }
            if (!ok_ring) {
                for (int i = 0; i < 16; i++) m->luma_ring[i] = nil;
                m->pso_luma160 = nil;
                CFRelease(m->tex_cache); VTDecompressionSessionInvalidate(m->dec_session); CFRelease(m->dec_session);
                CFRelease(m->dec_fmt); free(m); return NULL;
            }
            return (void *)m;
        }

        m->pso_pyr_down4 = xum_compile_cached_pso(dev, XUM_MOTION_MSL, msl_len, "xum_pyr_down4_kernel", err_buf, sizeof(err_buf));
        m->pso_flow_est = xum_compile_cached_pso(dev, XUM_MOTION_MSL, msl_len, "xum_flow_est_kernel", err_buf, sizeof(err_buf));
        m->pso_flow_smooth = xum_compile_cached_pso(dev, XUM_MOTION_MSL, msl_len, "xum_flow_smooth_kernel", err_buf, sizeof(err_buf));
        m->pso_render = xum_compile_cached_pso(dev, XUM_MOTION_MSL, msl_len, "xum_motion_render_nv12", err_buf, sizeof(err_buf));
        if (!m->pso_pyr_down4 || !m->pso_flow_est || !m->pso_flow_smooth || !m->pso_render) {
            CFRelease(m->tex_cache); VTDecompressionSessionInvalidate(m->dec_session); CFRelease(m->dec_session);
            CFRelease(m->dec_fmt); fclose(m->out_fp); free(m); return NULL;
        }
        m->pw = (uint32_t)((w + 3) / 4);
        m->ph = (uint32_t)((h + 3) / 4);
        if (m->pw < 16) m->pw = 16;
        if (m->ph < 16) m->ph = 16;
        for (int i = 0; i < XUM_FLOW_RING; i++) {
            MTLTextureDescriptor *pd = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatR8Unorm
                                                                                          width:m->pw height:m->ph mipmapped:NO];
            pd.usage = MTLTextureUsageShaderRead | MTLTextureUsageShaderWrite;
            pd.storageMode = MTLStorageModePrivate;
            m->pyr_prev[i] = [dev newTextureWithDescriptor:pd];
            m->pyr_curr[i] = [dev newTextureWithDescriptor:pd];
            MTLTextureDescriptor *fd = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA16Float
                                                                                          width:m->fw height:m->fh mipmapped:NO];
            fd.usage = MTLTextureUsageShaderRead | MTLTextureUsageShaderWrite;
            fd.storageMode = MTLStorageModePrivate;
            m->flow_raw[i] = [dev newTextureWithDescriptor:fd];
            m->flow_smooth[i] = [dev newTextureWithDescriptor:fd];
        }
        m->dummy_y = mot_make_dummy_tex(dev, MTLPixelFormatR8Unorm, 1, 1);
        m->dummy_uv = mot_make_dummy_tex(dev, MTLPixelFormatRG8Unorm, 1, 1);
        m->dummy_flow = mot_make_dummy_tex(dev, MTLPixelFormatRGBA16Float, 1, 1);

        OSType dst_cv_fmt = (m->dst_hdr > 0) ? kCVPixelFormatType_420YpCbCr10BiPlanarVideoRange
                                             : kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange;
        NSDictionary *pa = @{
            (__bridge NSString *)kCVPixelBufferPixelFormatTypeKey : @(dst_cv_fmt),
            (__bridge NSString *)kCVPixelBufferWidthKey : @(m->w),
            (__bridge NSString *)kCVPixelBufferHeightKey : @(m->h),
            (__bridge NSString *)kCVPixelBufferIOSurfacePropertiesKey : @{},
            (__bridge NSString *)kCVPixelBufferMetalCompatibilityKey : @YES
        };
        if (CVPixelBufferPoolCreate(kCFAllocatorDefault, NULL, (__bridge CFDictionaryRef)pa, &m->dst_pool) != kCVReturnSuccess) {
            CFRelease(m->tex_cache); VTDecompressionSessionInvalidate(m->dec_session); CFRelease(m->dec_session);
            CFRelease(m->dec_fmt); fclose(m->out_fp); free(m); return NULL;
        }

        CMVideoCodecType ctype = kCMVideoCodecType_HEVC;
        if (m->dst_codec == XUM_CODEC_H264) ctype = kCMVideoCodecType_H264;
        else if (m->dst_codec == XUM_CODEC_PRORES) ctype = kCMVideoCodecType_AppleProRes422;
        NSDictionary *espec = @{ (__bridge NSString *)kVTVideoEncoderSpecification_EnableHardwareAcceleratedVideoEncoder : @YES };
        if (VTCompressionSessionCreate(kCFAllocatorDefault, m->w, m->h, ctype,
                                       (__bridge CFDictionaryRef)espec, NULL, NULL,
                                       mot_enc_cb, m, &m->enc_session) != noErr || !m->enc_session) {
            CVPixelBufferPoolRelease(m->dst_pool); CFRelease(m->tex_cache);
            VTDecompressionSessionInvalidate(m->dec_session); CFRelease(m->dec_session);
            CFRelease(m->dec_fmt); fclose(m->out_fp); free(m); return NULL;
        }
        VTSessionSetProperty(m->enc_session, kVTCompressionPropertyKey_RealTime, kCFBooleanFalse);
        VTSessionSetProperty(m->enc_session, kVTCompressionPropertyKey_AllowFrameReordering, kCFBooleanFalse);
        VTSessionSetProperty(m->enc_session, kVTCompressionPropertyKey_MaxKeyFrameInterval, (__bridge CFTypeRef)@(m->gop));
        if (m->dst_codec != XUM_CODEC_PRORES) {
            if (m->bitrate_bps > 0) {
                VTSessionSetProperty(m->enc_session, kVTCompressionPropertyKey_AverageBitRate, (__bridge CFTypeRef)@(m->bitrate_bps));
            } else {
                float q = (m->quality > 0.05f && m->quality <= 1.0f) ? m->quality : 0.72f;
                VTSessionSetProperty(m->enc_session, kVTCompressionPropertyKey_Quality, (__bridge CFTypeRef)@(q));
            }
        }
        if (m->dst_codec == XUM_CODEC_HEVC && m->dst_hdr > 0) {
            VTSessionSetProperty(m->enc_session, kVTCompressionPropertyKey_ProfileLevel, kVTProfileLevel_HEVC_Main10_AutoLevel);
        }
        if (m->dst_hdr > 0) {
            VTSessionSetProperty(m->enc_session, kVTCompressionPropertyKey_ColorPrimaries, kCVImageBufferColorPrimaries_ITU_R_2020);
            VTSessionSetProperty(m->enc_session, kVTCompressionPropertyKey_TransferFunction,
                                 (m->dst_hdr == 2) ? kCVImageBufferTransferFunction_ITU_R_2100_HLG
                                                   : kCVImageBufferTransferFunction_SMPTE_ST_2084_PQ);
            VTSessionSetProperty(m->enc_session, kVTCompressionPropertyKey_YCbCrMatrix, kCVImageBufferYCbCrMatrix_ITU_R_2020);
        } else {
            VTSessionSetProperty(m->enc_session, kVTCompressionPropertyKey_ColorPrimaries, kCVImageBufferColorPrimaries_ITU_R_709_2);
            VTSessionSetProperty(m->enc_session, kVTCompressionPropertyKey_TransferFunction, kCVImageBufferTransferFunction_ITU_R_709_2);
            VTSessionSetProperty(m->enc_session, kVTCompressionPropertyKey_YCbCrMatrix, kCVImageBufferYCbCrMatrix_ITU_R_709_2);
        }
        VTCompressionSessionPrepareToEncodeFrames(m->enc_session);
        m->enc_serial_q = dispatch_queue_create("xum.mot.enc", DISPATCH_QUEUE_SERIAL);
        m->in_flight_sem = dispatch_semaphore_create(6);
        return (void *)m;
    }
}

int64_t xum_mot_feed(void *handle, const uint8_t *pkt, int64_t sz,
                     int64_t pts, int64_t dts, int64_t dur, int64_t ts) {
    XumMotionPipe *m = (XumMotionPipe *)handle;
    if (!m || !m->dec_session || !pkt || sz <= 0) return -1;
    dispatch_semaphore_wait(m->dec_sem, DISPATCH_TIME_FOREVER);
    pthread_mutex_lock(&m->dec_lock);
    m->inflight_held++;
    pthread_mutex_unlock(&m->dec_lock);

    CMBlockBufferRef bb = NULL;
    OSStatus st = CMBlockBufferCreateWithMemoryBlock(
        kCFAllocatorDefault, NULL, (size_t)sz, kCFAllocatorDefault, NULL, 0, (size_t)sz, 0, &bb);
    if (st != kCMBlockBufferNoErr || !bb) {
        pthread_mutex_lock(&m->dec_lock); if (m->inflight_held > 0) m->inflight_held--; pthread_mutex_unlock(&m->dec_lock);
        dispatch_semaphore_signal(m->dec_sem);
        return -2;
    }
    CMBlockBufferReplaceDataBytes(pkt, bb, 0, (size_t)sz);
    int32_t tscale = (ts > 0) ? (int32_t)ts : 90000;
    CMSampleTimingInfo timing = {
        .duration = (dur > 0) ? CMTimeMake(dur, tscale) : kCMTimeInvalid,
        .presentationTimeStamp = CMTimeMake(pts, tscale),
        .decodeTimeStamp = CMTimeMake(dts, tscale)
    };
    size_t sample_sz = (size_t)sz;
    CMSampleBufferRef sbuf = NULL;
    st = CMSampleBufferCreateReady(kCFAllocatorDefault, bb, m->dec_fmt, 1, 1, &timing, 1, &sample_sz, &sbuf);
    CFRelease(bb);
    if (st != noErr || !sbuf) {
        pthread_mutex_lock(&m->dec_lock); if (m->inflight_held > 0) m->inflight_held--; pthread_mutex_unlock(&m->dec_lock);
        dispatch_semaphore_signal(m->dec_sem);
        return -3;
    }
    VTDecodeFrameFlags fl = kVTDecodeFrame_EnableAsynchronousDecompression | kVTDecodeFrame_EnableTemporalProcessing;
    VTDecodeInfoFlags ofl = 0;
    st = VTDecompressionSessionDecodeFrame(m->dec_session, sbuf, fl, NULL, &ofl);
    CFRelease(sbuf);
    if (st != noErr) {
        pthread_mutex_lock(&m->dec_lock); if (m->inflight_held > 0) m->inflight_held--; pthread_mutex_unlock(&m->dec_lock);
        dispatch_semaphore_signal(m->dec_sem);
        return (int64_t)st;
    }
    return 0;
}

int64_t xum_mot_flush_dec(void *handle) {
    XumMotionPipe *m = (XumMotionPipe *)handle;
    if (!m) return -1;
    if (m->dec_session) VTDecompressionSessionWaitForAsynchronousFrames(m->dec_session);
    pthread_mutex_lock(&m->dec_lock);
    while (m->gpu_pending > 0) {
        pthread_cond_wait(&m->dec_cond, &m->dec_lock);
    }
    m->flushed = 1;
    pthread_cond_broadcast(&m->dec_cond);
    pthread_mutex_unlock(&m->dec_lock);
    return 0;
}

// Advances sliding 2-frame NV12 IOSurface window: prev = curr; curr = next decoded frame.
// Returns 1 if a new frame was obtained, 0 on clean EOF.
int64_t xum_mot_advance(void *handle) {
    XumMotionPipe *m = (XumMotionPipe *)handle;
    if (!m) return 0;
    CVPixelBufferRef next_pb = mot_dec_pop(m);
    if (!next_pb) return 0;
    if (m->prev_pb) CVPixelBufferRelease(m->prev_pb);
    m->prev_pb = m->curr_pb;
    m->curr_pb = next_pb;
    m->flow_valid = 0;
    m->flow_slot = (m->flow_slot + 1) % XUM_FLOW_RING;
    return 1;
}

int64_t xum_mot_render(void *handle, int64_t mode, double frac, double scale,
                       double pan_x, double pan_y, double fade_black,
                       int64_t out_pts, int64_t out_dur) {
    XumMotionPipe *m = (XumMotionPipe *)handle;
    if (!m || !m->curr_pb) return -1;
    @autoreleasepool {
        dispatch_semaphore_wait(m->in_flight_sem, DISPATCH_TIME_FOREVER);
        CVPixelBufferRef dstPB = NULL;
        if (CVPixelBufferPoolCreatePixelBuffer(kCFAllocatorDefault, m->dst_pool, &dstPB) != kCVReturnSuccess || !dstPB) {
            dispatch_semaphore_signal(m->in_flight_sem);
            return -2;
        }

        CVPixelBufferRef holdPrev = m->prev_pb ? CVPixelBufferRetain(m->prev_pb) : NULL;
        CVPixelBufferRef holdCurr = CVPixelBufferRetain(m->curr_pb);

        CVMetalTextureRef pYRef = NULL, pUVRef = NULL, cYRef = NULL, cUVRef = NULL;
        CVMetalTextureRef dYRef = NULL, dUVRef = NULL;
        uint32_t w = (uint32_t)m->w, h = (uint32_t)m->h;

        MTLPixelFormat syf  = m->src_p010 ? MTLPixelFormatR16Unorm  : MTLPixelFormatR8Unorm;
        MTLPixelFormat suvf = m->src_p010 ? MTLPixelFormatRG16Unorm : MTLPixelFormatRG8Unorm;
        MTLPixelFormat dyf  = (m->dst_hdr > 0) ? MTLPixelFormatR16Unorm  : MTLPixelFormatR8Unorm;
        MTLPixelFormat duvf = (m->dst_hdr > 0) ? MTLPixelFormatRG16Unorm : MTLPixelFormatRG8Unorm;

        id<MTLTexture> tPrevY = m->dummy_y, tPrevUV = m->dummy_uv;
        if (holdPrev) {
            CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, m->tex_cache, holdPrev, NULL, syf,
                CVPixelBufferGetWidthOfPlane(holdPrev, 0), CVPixelBufferGetHeightOfPlane(holdPrev, 0), 0, &pYRef);
            CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, m->tex_cache, holdPrev, NULL, suvf,
                CVPixelBufferGetWidthOfPlane(holdPrev, 1), CVPixelBufferGetHeightOfPlane(holdPrev, 1), 1, &pUVRef);
            if (pYRef) tPrevY = CVMetalTextureGetTexture(pYRef);
            if (pUVRef) tPrevUV = CVMetalTextureGetTexture(pUVRef);
        }
        CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, m->tex_cache, holdCurr, NULL, syf,
            CVPixelBufferGetWidthOfPlane(holdCurr, 0), CVPixelBufferGetHeightOfPlane(holdCurr, 0), 0, &cYRef);
        CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, m->tex_cache, holdCurr, NULL, suvf,
            CVPixelBufferGetWidthOfPlane(holdCurr, 1), CVPixelBufferGetHeightOfPlane(holdCurr, 1), 1, &cUVRef);
        id<MTLTexture> tCurrY = cYRef ? CVMetalTextureGetTexture(cYRef) : m->dummy_y;
        id<MTLTexture> tCurrUV = cUVRef ? CVMetalTextureGetTexture(cUVRef) : m->dummy_uv;

        if (CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, m->tex_cache, dstPB, NULL, dyf, w, h, 0, &dYRef) != kCVReturnSuccess ||
            CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, m->tex_cache, dstPB, NULL, duvf, w / 2, h / 2, 1, &dUVRef) != kCVReturnSuccess) {
            if (pYRef) CFRelease(pYRef); if (pUVRef) CFRelease(pUVRef);
            if (cYRef) CFRelease(cYRef); if (cUVRef) CFRelease(cUVRef);
            if (dYRef) CFRelease(dYRef); if (dUVRef) CFRelease(dUVRef);
            if (holdPrev) CVPixelBufferRelease(holdPrev);
            CVPixelBufferRelease(holdCurr);
            CVPixelBufferRelease(dstPB);
            dispatch_semaphore_signal(m->in_flight_sem);
            return -3;
        }

        float step_sc = (float)h / 720.0f;
        if (step_sc < 1.0f) step_sc = 1.0f;
        if (step_sc > 2.5f) step_sc = 2.5f;

        uint32_t mot_flags = (holdPrev ? 1u : 0u) | (m->src_p010 ? 2u : 0u) | ((m->dst_hdr > 0) ? 4u : 0u);
        XumMotUni uni = {
            .w = w, .h = h, .fw = m->fw, .fh = m->fh,
            .mode = (uint32_t)mode,
            .has_prev = mot_flags,
            .frac = (float)frac,
            .scale = (float)scale,
            .pan_x = (float)pan_x,
            .pan_y = (float)pan_y,
            .fade_black = (float)fade_black,
            .step_sc = step_sc
        };

        int fslot = m->flow_slot;
        id<MTLCommandBuffer> cmd = [m->mtl_queue commandBuffer];
        // Compute true 3-level Gaussian pyramid bidirectional optical flow ONLY ONCE per source frame pair!
        if (mode == 2 && holdPrev && !m->flow_valid) {
            id<MTLComputeCommandEncoder> e0a = [cmd computeCommandEncoder];
            [e0a setComputePipelineState:m->pso_pyr_down4];
            [e0a setTexture:tPrevY atIndex:0];
            [e0a setTexture:m->pyr_prev[fslot] atIndex:1];
            [e0a dispatchThreads:MTLSizeMake(m->pw, m->ph, 1) threadsPerThreadgroup:MTLSizeMake(16, 16, 1)];
            [e0a endEncoding];

            id<MTLComputeCommandEncoder> e0b = [cmd computeCommandEncoder];
            [e0b setComputePipelineState:m->pso_pyr_down4];
            [e0b setTexture:tCurrY atIndex:0];
            [e0b setTexture:m->pyr_curr[fslot] atIndex:1];
            [e0b dispatchThreads:MTLSizeMake(m->pw, m->ph, 1) threadsPerThreadgroup:MTLSizeMake(16, 16, 1)];
            [e0b endEncoding];

            id<MTLComputeCommandEncoder> e1 = [cmd computeCommandEncoder];
            [e1 setComputePipelineState:m->pso_flow_est];
            [e1 setTexture:tPrevY atIndex:0];
            [e1 setTexture:tCurrY atIndex:1];
            [e1 setTexture:m->pyr_prev[fslot] atIndex:2];
            [e1 setTexture:m->pyr_curr[fslot] atIndex:3];
            [e1 setTexture:m->flow_raw[fslot] atIndex:4];
            [e1 setBytes:&uni length:sizeof(uni) atIndex:0];
            [e1 dispatchThreads:MTLSizeMake(m->fw, m->fh, 1) threadsPerThreadgroup:MTLSizeMake(8, 8, 1)];
            [e1 endEncoding];

            id<MTLComputeCommandEncoder> e2 = [cmd computeCommandEncoder];
            [e2 setComputePipelineState:m->pso_flow_smooth];
            [e2 setTexture:m->flow_raw[fslot] atIndex:0];
            [e2 setTexture:m->flow_smooth[fslot] atIndex:1];
            [e2 setBytes:&uni length:sizeof(uni) atIndex:0];
            [e2 dispatchThreads:MTLSizeMake(m->fw, m->fh, 1) threadsPerThreadgroup:MTLSizeMake(8, 8, 1)];
            [e2 endEncoding];
            m->flow_valid = 1;
            m->flow_passes++;
        }

        id<MTLComputeCommandEncoder> e3 = [cmd computeCommandEncoder];
        [e3 setComputePipelineState:m->pso_render];
        [e3 setTexture:tPrevY atIndex:0];
        [e3 setTexture:tPrevUV atIndex:1];
        [e3 setTexture:tCurrY atIndex:2];
        [e3 setTexture:tCurrUV atIndex:3];
        [e3 setTexture:((mode == 2 && holdPrev) ? m->flow_smooth[fslot] : m->dummy_flow) atIndex:4];
        [e3 setTexture:CVMetalTextureGetTexture(dYRef) atIndex:5];
        [e3 setTexture:CVMetalTextureGetTexture(dUVRef) atIndex:6];
        [e3 setBytes:&uni length:sizeof(uni) atIndex:0];
        [e3 dispatchThreads:MTLSizeMake((w + 1) / 2, (h + 1) / 2, 1) threadsPerThreadgroup:MTLSizeMake(16, 16, 1)];
        [e3 endEncoding];

        [cmd addCompletedHandler:^(id<MTLCommandBuffer> cb) {
            if (pYRef) CFRelease(pYRef);
            if (pUVRef) CFRelease(pUVRef);
            if (cYRef) CFRelease(cYRef);
            if (cUVRef) CFRelease(cUVRef);
            if (dYRef) CFRelease(dYRef);
            if (dUVRef) CFRelease(dUVRef);
            if (holdPrev) CVPixelBufferRelease(holdPrev);
            CVPixelBufferRelease(holdCurr);

            if (cb.status != MTLCommandBufferStatusCompleted) {
                m->last_err = -11;
                CVPixelBufferRelease(dstPB);
                dispatch_semaphore_signal(m->in_flight_sem);
                return;
            }
            dispatch_async(m->enc_serial_q, ^{
                m->frames_rendered++;
                m->zero_copy_frames++;
                CMTime cm_pts = CMTimeMake(out_pts, m->timescale);
                CMTime cm_dur = (out_dur > 0) ? CMTimeMake(out_dur, m->timescale) : kCMTimeInvalid;
                VTEncodeInfoFlags efl = 0;
                OSStatus est = VTCompressionSessionEncodeFrame(m->enc_session, dstPB, cm_pts, cm_dur, NULL, NULL, &efl);
                if (est != noErr) m->last_err = (int32_t)est;
                CVPixelBufferRelease(dstPB);
                dispatch_semaphore_signal(m->in_flight_sem);
            });
        }];
        [cmd commit];
        return (int64_t)m->last_err;
    }
}

// Pops next PTS-ordered 160x90 anti-aliased luma frame already computed asynchronously on Metal GPU!
// Zero GPU stalls, 576x less memory traffic at 4K. Returns 14400 on frame, 0 on clean EOF.
int64_t xum_mot_pop_luma160(void *handle, uint8_t *dst_14400) {
    XumMotionPipe *m = (XumMotionPipe *)handle;
    if (!m || !dst_14400 || !m->analysis_only) return 0;
    uint8_t *lp = NULL;
    pthread_mutex_lock(&m->dec_lock);
    while (1) {
        if (m->q_len > m->reorder_depth || (m->flushed && m->q_len > 0)) {
            int best = 0;
            for (int i = 1; i < m->q_len; i++) {
                if (m->q[i].pts < m->q[best].pts) best = i;
            }
            lp = m->q[best].luma160;
            for (int i = best; i + 1 < m->q_len; i++) m->q[i] = m->q[i + 1];
            m->q_len--;
            if (m->inflight_held > 0) m->inflight_held--;
            pthread_mutex_unlock(&m->dec_lock);
            dispatch_semaphore_signal(m->dec_sem);
            break;
        }
        if (m->flushed && m->q_len == 0 && m->gpu_pending == 0) {
            pthread_mutex_unlock(&m->dec_lock);
            return 0;
        }
        pthread_cond_wait(&m->dec_cond, &m->dec_lock);
    }
    if (!lp) return 0;
    memcpy(dst_14400, lp, 160 * 90);
    free(lp);
    m->frames_rendered++;
    m->zero_copy_frames++;
    return 160 * 90;
}

int64_t xum_mot_finish(void *handle) {
    XumMotionPipe *m = (XumMotionPipe *)handle;
    if (!m) return -1;
    @autoreleasepool {
        if (m->in_flight_sem) {
            for (int i = 0; i < 6; i++) dispatch_semaphore_wait(m->in_flight_sem, DISPATCH_TIME_FOREVER);
            for (int i = 0; i < 6; i++) dispatch_semaphore_signal(m->in_flight_sem);
        }
        if (m->enc_serial_q) dispatch_sync(m->enc_serial_q, ^{});
        if (m->enc_session) VTCompressionSessionCompleteFrames(m->enc_session, kCMTimeInvalid);
        if (m->out_fp) { fflush(m->out_fp); fclose(m->out_fp); m->out_fp = NULL; }
        if (m->tex_cache) CVMetalTextureCacheFlush(m->tex_cache, 0);
        return (int64_t)m->last_err;
    }
}

int64_t xum_mot_extra_len(void *handle) {
    XumMotionPipe *m = (XumMotionPipe *)handle;
    return m ? (int64_t)m->extradata_len : 0;
}

int64_t xum_mot_extra_copy(void *handle, uint8_t *dst, int64_t cap) {
    XumMotionPipe *m = (XumMotionPipe *)handle;
    if (!m || !dst || !m->extradata || m->extradata_len <= 0 || cap < m->extradata_len) return -1;
    memcpy(dst, m->extradata, (size_t)m->extradata_len);
    return (int64_t)m->extradata_len;
}

int64_t xum_mot_sample_count(void *handle) {
    XumMotionPipe *m = (XumMotionPipe *)handle;
    return m ? m->sample_count : 0;
}

int64_t xum_mot_sample_field(void *handle, int64_t idx, int64_t field) {
    XumMotionPipe *m = (XumMotionPipe *)handle;
    if (!m || idx < 0 || idx >= m->sample_count) return 0;
    XumMotSample s = m->samples[idx];
    if (field == 0) return s.offset;
    if (field == 1) return s.size;
    if (field == 2) return s.pts;
    if (field == 3) return s.dts;
    if (field == 4) return s.duration;
    return s.is_key;
}

int64_t xum_mot_stat(void *handle, int64_t key) {
    XumMotionPipe *m = (XumMotionPipe *)handle;
    if (!m) return 0;
    if (key == 0) return m->frames_rendered;
    if (key == 1) return m->zero_copy_frames;
    if (key == 2) return m->flow_passes;
    return (int64_t)m->last_err;
}

void xum_mot_destroy(void *handle) {
    XumMotionPipe *m = (XumMotionPipe *)handle;
    if (!m) return;
    @autoreleasepool {
        if (m->dec_session) { VTDecompressionSessionInvalidate(m->dec_session); CFRelease(m->dec_session); }
        if (m->dec_fmt) CFRelease(m->dec_fmt);
        pthread_mutex_lock(&m->dec_lock);
        while (m->gpu_pending > 0) {
            pthread_cond_wait(&m->dec_cond, &m->dec_lock);
        }
        for (int i = 0; i < m->q_len; i++) {
            if (m->q[i].pb) CVPixelBufferRelease(m->q[i].pb);
            if (m->q[i].luma160) free(m->q[i].luma160);
        }
        free(m->q); m->q = NULL; m->q_len = 0;
        while (m->inflight_held > 0) {
            m->inflight_held--;
            if (m->dec_sem) dispatch_semaphore_signal(m->dec_sem);
        }
        pthread_mutex_unlock(&m->dec_lock);
        if (m->prev_pb) CVPixelBufferRelease(m->prev_pb);
        if (m->curr_pb) CVPixelBufferRelease(m->curr_pb);
        if (m->enc_session) { VTCompressionSessionInvalidate(m->enc_session); CFRelease(m->enc_session); }
        if (m->dst_pool) CVPixelBufferPoolRelease(m->dst_pool);
        if (m->tex_cache) CFRelease(m->tex_cache);
        if (m->out_fp) fclose(m->out_fp);
        free(m->extradata);
        free(m->samples);
        pthread_cond_destroy(&m->dec_cond);
        pthread_mutex_destroy(&m->dec_lock);
        pthread_mutex_destroy(&m->out_lock);
        m->dec_sem = nil; m->enc_serial_q = nil; m->in_flight_sem = nil;
        for (int i = 0; i < XUM_FLOW_RING; i++) {
            m->pyr_prev[i] = nil; m->pyr_curr[i] = nil;
            m->flow_raw[i] = nil; m->flow_smooth[i] = nil;
        }
        m->dummy_y = nil; m->dummy_uv = nil; m->dummy_flow = nil;
        m->pso_pyr_down4 = nil; m->pso_flow_est = nil; m->pso_flow_smooth = nil; m->pso_render = nil;
        m->pso_luma160 = nil;
        for (int i = 0; i < 16; i++) m->luma_ring[i] = nil;
        m->mtl_queue = nil; m->mtl_device = nil;
        free(m);
    }
}
