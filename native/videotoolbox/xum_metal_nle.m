// Modular 100% Zero-Copy Apple Metal GPU NLE Timeline, O(1-GOP) Reverse & Broadcast Slate Engine (`xum_metal_nle.m`):
//   Eliminates the final 3 CPU RGBA staging paths in xum:
//     1. `xum slate`    — 100% Zero-Copy Procedural Metal SMPTE Broadcast Leader + CoreText UTF-8/CJK Title/Digits (native 1080p/4K!)
//     2. `xum reverse`  — 100% Zero-Copy O(1-GOP) NV12 IOSurface GOP Reversal & Boomerang (0 CPU pixels!)
//     3. `xum timeline` — 100% Zero-Copy Streaming Multi-Clip NLE with O(transition) NV12 IOSurface tail ring,
//                         aspect-cover mixed-resolution scaling, and 8 cinema GPU transitions (xfade, fade, wipe, iris, zoom, glitch-cut, spin, burn)!

#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import <VideoToolbox/VideoToolbox.h>
#import <CoreMedia/CoreMedia.h>
#import <CoreVideo/CoreVideo.h>
#import <CoreGraphics/CoreGraphics.h>
#import <CoreText/CoreText.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define XUM_CODEC_H264   1
#define XUM_CODEC_HEVC   2
#define XUM_CODEC_PRORES 6

// Shared helpers from xum_apple_media.m (unified MTLBinaryArchive cache & CoreText badge renderer!)
extern CMVideoFormatDescriptionRef make_format_desc(int32_t codec, int32_t w, int32_t h,
                                                    const uint8_t *extradata, int32_t extradata_len);
extern id<MTLComputePipelineState> xum_compile_cached_pso(id<MTLDevice> dev, const char *msl_src,
                                                          int64_t msl_len, const char *fn_name,
                                                          char *err_buf, int64_t err_cap);
extern id<MTLTexture> render_dual_badge_texture(id<MTLDevice> dev, const char *utf8,
                                                int dst_h, double ar, double ag, double ab,
                                                int is_title, uint32_t *out_w, uint32_t *out_h);

typedef struct {
    int64_t offset;
    int64_t size;
    int64_t pts;
    int64_t dts;
    int64_t duration;
    int64_t is_key;
} XumNleSample;

typedef struct {
    CVPixelBufferRef pb;
    int64_t pts;
} XumNleFrame;

typedef struct {
    uint32_t dst_w, dst_h;
    uint32_t mode;       // 0=curr only, 1=xfade, 2=fade(dip-to-black), 3=wipe, 4=iris, 5=zoom, 6=glitch-cut, 7=spin, 8=burn
    uint32_t has_a;
    float    t;          // transition progress [0..1]
    float    ar_a;       // aspect ratio of A (tail)
    float    ar_b;       // aspect ratio of B (curr)
    uint32_t flags;      // bit0=a_2020, bit1=b_2020, bit2=dst_2020
} XumNleCompUni;

typedef struct {
    uint32_t dst_w, dst_h;
    uint32_t count_num;  // 1..10
    uint32_t is_2pop;
    float    frac;       // [0..1) radar sweep fraction
    uint32_t tw, th;     // titleTex dims
    uint32_t cw, ch;     // clientTex dims
    uint32_t sw, sh;     // specTex dims
    uint32_t pw, ph;     // 2-pop badge dims
    uint32_t dw, dh;     // digit atlas single-cell dims (10 digits horizontally: 1..9, 10)
    uint32_t pad0;
} XumSlateUni;

static const char *XUM_NLE_MSL =
"#include <metal_stdlib>\n"
"using namespace metal;\n"
"struct NleCompUni {\n"
"    uint dst_w, dst_h, mode, has_a;\n"
"    float t, ar_a, ar_b;\n"
"    uint flags;\n"
"};\n"
"struct SlateUni {\n"
"    uint dst_w, dst_h, count_num, is_2pop;\n"
"    float frac;\n"
"    uint tw, th, cw, ch, sw, sh, pw, ph, dw, dh, dst_2020;\n"
"};\n"
"static inline float3 n_sample_nv12_cover(texture2d<float, access::sample> tY,\n"
"                                         texture2d<float, access::sample> tUV,\n"
"                                         sampler samp, float2 uv, float src_ar, float dst_ar, bool is2020) {\n"
"    float2 suv = uv;\n"
"    if (src_ar > 0.01f && dst_ar > 0.01f) {\n"
"        if (src_ar > dst_ar) { suv.x = (uv.x - 0.5f) * (dst_ar / src_ar) + 0.5f; }\n"
"        else { suv.y = (uv.y - 0.5f) * (src_ar / dst_ar) + 0.5f; }\n"
"    }\n"
"    suv = clamp(suv, 0.0f, 1.0f);\n"
"    float fy = (tY.sample(samp, suv).r - (16.0f / 255.0f)) * (255.0f / 219.0f);\n"
"    float2 c = tUV.sample(samp, suv).rg;\n"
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
"static inline float3 n_rgb_to_nv12(float3 rgb, bool is2020) {\n"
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
"static inline float3 eval_nle_px(uint px, uint py,\n"
"                                 texture2d<float, access::sample> aY, texture2d<float, access::sample> aUV,\n"
"                                 texture2d<float, access::sample> bY, texture2d<float, access::sample> bUV,\n"
"                                 sampler samp, constant NleCompUni &u) {\n"
"    float2 uv = (float2(float(px), float(py)) + 0.5f) / float2(float(u.dst_w), float(u.dst_h));\n"
"    float dst_ar = float(u.dst_w) / max(1.0f, float(u.dst_h));\n"
"    bool a2020 = ((u.flags & 1u) != 0u);\n"
"    bool b2020 = ((u.flags & 2u) != 0u);\n"
"    bool d2020 = ((u.flags & 4u) != 0u);\n"
"    if (u.mode == 0u || u.has_a == 0u) {\n"
"        return n_rgb_to_nv12(n_sample_nv12_cover(bY, bUV, samp, uv, u.ar_b, dst_ar, b2020), d2020);\n"
"    }\n"
"    float t = clamp(u.t, 0.0f, 1.0f);\n"
"    float sm = t * t * (3.0f - 2.0f * t);\n"
"    float3 rgb;\n"
"    if (u.mode == 1u) {\n"
"        float3 ca = n_sample_nv12_cover(aY, aUV, samp, uv, u.ar_a, dst_ar, a2020);\n"
"        float3 cb = n_sample_nv12_cover(bY, bUV, samp, uv, u.ar_b, dst_ar, b2020);\n"
"        rgb = mix(ca, cb, sm);\n"
"    } else if (u.mode == 2u) {\n"
"        if (t < 0.5f) {\n"
"            rgb = n_sample_nv12_cover(aY, aUV, samp, uv, u.ar_a, dst_ar, a2020) * (1.0f - t * 2.0f);\n"
"        } else {\n"
"            rgb = n_sample_nv12_cover(bY, bUV, samp, uv, u.ar_b, dst_ar, b2020) * ((t - 0.5f) * 2.0f);\n"
"        }\n"
"    } else if (u.mode == 3u) {\n"
"        float3 ca = n_sample_nv12_cover(aY, aUV, samp, uv, u.ar_a, dst_ar, a2020);\n"
"        float3 cb = n_sample_nv12_cover(bY, bUV, samp, uv, u.ar_b, dst_ar, b2020);\n"
"        float m = smoothstep(sm - 0.025f, sm + 0.025f, uv.x);\n"
"        float glow = exp(-abs(uv.x - sm) * 65.0f) * sin(t * 3.1415926f);\n"
"        rgb = clamp(mix(cb, ca, m) + float3(0.35f, 0.85f, 1.0f) * glow * 0.65f, 0.0f, 1.0f);\n"
"    } else if (u.mode == 4u) {\n"
"        float3 ca = n_sample_nv12_cover(aY, aUV, samp, uv, u.ar_a, dst_ar, a2020);\n"
"        float3 cb = n_sample_nv12_cover(bY, bUV, samp, uv, u.ar_b, dst_ar, b2020);\n"
"        float d = length((uv - 0.5f) * float2(dst_ar, 1.0f));\n"
"        float r = sm * length(float2(0.5f * dst_ar, 0.5f)) * 1.08f;\n"
"        float m = smoothstep(r - 0.03f, r + 0.03f, d);\n"
"        float ring = exp(-abs(d - r) * 55.0f) * sin(t * 3.1415926f);\n"
"        rgb = clamp(mix(cb, ca, m) + float3(0.95f, 0.78f, 0.35f) * ring * 0.70f, 0.0f, 1.0f);\n"
"    } else if (u.mode == 5u) {\n"
"        float scA = 1.0f + sm * 0.55f;\n"
"        float scB = 1.0f + (1.0f - sm) * 0.55f;\n"
"        float3 ca = n_sample_nv12_cover(aY, aUV, samp, (uv - 0.5f) / scA + 0.5f, u.ar_a, dst_ar, a2020);\n"
"        float3 cb = n_sample_nv12_cover(bY, bUV, samp, (uv - 0.5f) / scB + 0.5f, u.ar_b, dst_ar, b2020);\n"
"        rgb = mix(ca, cb, sm);\n"
"    } else if (u.mode == 6u) {\n"
"        float env = sin(t * 3.1415926f);\n"
"        float off = sin(floor(uv.y * 26.0f) * 19.7f + t * 47.0f) * 0.045f * env;\n"
"        float3 ca = n_sample_nv12_cover(aY, aUV, samp, uv + float2(off, 0.0f), u.ar_a, dst_ar, a2020);\n"
"        float3 cb = n_sample_nv12_cover(bY, bUV, samp, uv - float2(off, 0.0f), u.ar_b, dst_ar, b2020);\n"
"        rgb = clamp(mix(ca, cb, sm) + float3(0.18f, 0.02f, 0.25f) * (abs(off) * 14.0f), 0.0f, 1.0f);\n"
"    } else if (u.mode == 7u) {\n"
"        float ang = sin(t * 3.1415926f) * 1.35f;\n"
"        float c = cos(ang), s = sin(ang);\n"
"        float2 p = uv - 0.5f;\n"
"        float2 ruv = float2(p.x * c - p.y * s, p.x * s + p.y * c) + 0.5f;\n"
"        float3 ca = n_sample_nv12_cover(aY, aUV, samp, ruv, u.ar_a, dst_ar, a2020);\n"
"        float3 cb = n_sample_nv12_cover(bY, bUV, samp, float2(p.x * c + p.y * s, -p.x * s + p.y * c) + 0.5f, u.ar_b, dst_ar, b2020);\n"
"        rgb = mix(ca, cb, sm);\n"
"    } else {\n"
"        float3 ca = n_sample_nv12_cover(aY, aUV, samp, uv, u.ar_a, dst_ar, a2020);\n"
"        float3 cb = n_sample_nv12_cover(bY, bUV, samp, uv, u.ar_b, dst_ar, b2020);\n"
"        float n = 0.5f + 0.25f * sin(uv.x * 13.0f + uv.y * 9.0f) + 0.25f * cos(uv.y * 17.0f - uv.x * 7.0f);\n"
"        float th = sm * 1.25f - 0.12f;\n"
"        float m = smoothstep(th - 0.08f, th + 0.08f, n);\n"
"        float edge = exp(-abs(n - th) * 28.0f) * sin(t * 3.1415926f);\n"
"        rgb = clamp(mix(cb, ca, m) + float3(1.0f, 0.42f, 0.08f) * edge * 1.15f, 0.0f, 1.0f);\n"
"    }\n"
"    return n_rgb_to_nv12(rgb, d2020);\n"
"}\n"
"kernel void xum_nle_comp_nv12(\n"
"    texture2d<float, access::sample> aY  [[texture(0)]],\n"
"    texture2d<float, access::sample> aUV [[texture(1)]],\n"
"    texture2d<float, access::sample> bY  [[texture(2)]],\n"
"    texture2d<float, access::sample> bUV [[texture(3)]],\n"
"    texture2d<float, access::write>  dstY  [[texture(4)]],\n"
"    texture2d<float, access::write>  dstUV [[texture(5)]],\n"
"    constant NleCompUni &u [[buffer(0)]],\n"
"    uint2 gid [[thread_position_in_grid]]) {\n"
"    uint x0 = gid.x * 2u, y0 = gid.y * 2u;\n"
"    if (x0 >= u.dst_w || y0 >= u.dst_h) return;\n"
"    constexpr sampler samp(coord::normalized, address::clamp_to_edge, filter::linear);\n"
"    uint x1 = min(x0 + 1u, u.dst_w - 1u), y1 = min(y0 + 1u, u.dst_h - 1u);\n"
"    float3 p00 = eval_nle_px(x0, y0, aY, aUV, bY, bUV, samp, u);\n"
"    float3 p10 = eval_nle_px(x1, y0, aY, aUV, bY, bUV, samp, u);\n"
"    float3 p01 = eval_nle_px(x0, y1, aY, aUV, bY, bUV, samp, u);\n"
"    float3 p11 = eval_nle_px(x1, y1, aY, aUV, bY, bUV, samp, u);\n"
"    dstY.write(float4(p00.x, 0.0f, 0.0f, 1.0f), uint2(x0, y0));\n"
"    if (x0 + 1u < u.dst_w) dstY.write(float4(p10.x, 0.0f, 0.0f, 1.0f), uint2(x1, y0));\n"
"    if (y0 + 1u < u.dst_h) dstY.write(float4(p01.x, 0.0f, 0.0f, 1.0f), uint2(x0, y1));\n"
"    if (x0 + 1u < u.dst_w && y0 + 1u < u.dst_h) dstY.write(float4(p11.x, 0.0f, 0.0f, 1.0f), uint2(x1, y1));\n"
"    float2 avg = (p00.yz + p10.yz + p01.yz + p11.yz) * 0.25f;\n"
"    dstUV.write(float4(avg.x, avg.y, 0.0f, 1.0f), gid);\n"
"}\n"
"static inline float3 blend_over_pm(float3 bg, float4 fg) {\n"
"    return clamp(bg * (1.0f - fg.a) + fg.rgb, 0.0f, 1.0f);\n"
"}\n"
"static inline float3 eval_slate_px(uint px, uint py,\n"
"                                   texture2d<float, access::sample> titleTex,\n"
"                                   texture2d<float, access::sample> clientTex,\n"
"                                   texture2d<float, access::sample> specTex,\n"
"                                   texture2d<float, access::sample> popTex,\n"
"                                   texture2d<float, access::sample> digitAtlas,\n"
"                                   sampler samp, constant SlateUni &u) {\n"
"    float2 pf = float2(float(px), float(py)) + 0.5f;\n"
"    float2 sz = float2(float(u.dst_w), float(u.dst_h));\n"
"    float2 uv = pf / sz;\n"
"    float sc = max(1.0f, float(u.dst_h) / 1080.0f);\n"
"    float2 cen = sz * 0.5f;\n"
"    float2 dp = pf - cen;\n"
"    float d = length(dp);\n"
"    float rad = float(u.dst_h) * 0.34f;\n"
"    float rad_mid = rad * 0.72f;\n"
"    float rad_g = clamp(1.0f - dot(uv - 0.5f, uv - 0.5f) * 1.6f, 0.0f, 1.0f);\n"
"    float3 rgb = mix(float3(0.045f, 0.065f, 0.115f), float3(0.085f, 0.115f, 0.195f), rad_g);\n"
"    if (u.is_2pop != 0u) {\n"
"        // Classic 1-frame broadcast 2-pop flash accent!\n"
"        rgb = mix(float3(0.18f, 0.23f, 0.34f), float3(0.32f, 0.39f, 0.52f), rad_g);\n"
"    }\n"
"    // Sweeping radar wedge inside broadcast circle\n"
"    if (d <= rad + 2.0f * sc) {\n"
"        float ang = atan2(dp.x, -dp.y);\n"
"        if (ang < 0.0f) ang += 6.2831853f;\n"
"        float sweep = u.frac * 6.2831853f;\n"
"        float inside = 1.0f - smoothstep(rad - 1.0f * sc, rad + 1.0f * sc, d);\n"
"        float3 wcol = (ang <= sweep) ? float3(0.13f, 0.21f, 0.34f) : float3(0.045f, 0.070f, 0.125f);\n"
"        float trail = exp(-fmod(sweep - ang + 6.2831853f, 6.2831853f) * 3.5f) * 0.22f;\n"
"        wcol += float3(0.22f, 0.74f, 0.97f) * trail;\n"
"        rgb = mix(rgb, wcol, inside);\n"
"        // Outer white ring & inner subtle dashed/solid ring\n"
"        float ring_o = 1.0f - smoothstep(1.5f * sc, 3.5f * sc, abs(d - rad));\n"
"        float ring_m = 1.0f - smoothstep(1.0f * sc, 2.4f * sc, abs(d - rad_mid));\n"
"        rgb = mix(rgb, float3(0.89f, 0.92f, 0.96f), ring_o);\n"
"        rgb = mix(rgb, float3(0.34f, 0.44f, 0.58f), ring_m * 0.85f);\n"
"        // Sweeping radar arm line\n"
"        float2 arm_d = float2(sin(sweep), -cos(sweep));\n"
"        float proj = dot(dp, arm_d);\n"
"        if (proj >= 0.0f && proj <= rad) {\n"
"            float perp = abs(dp.x * arm_d.y - dp.y * arm_d.x);\n"
"            float arm_m = 1.0f - smoothstep(0.8f * sc, 2.4f * sc, perp);\n"
"            rgb = mix(rgb, float3(0.35f, 0.85f, 1.00f), arm_m * 0.90f);\n"
"        }\n"
"    }\n"
"    // Precision crosshairs\n"
"    if (d <= rad * 1.18f) {\n"
"        float ch_m = max(1.0f - smoothstep(0.6f * sc, 1.8f * sc, abs(dp.x)),\n"
"                         1.0f - smoothstep(0.6f * sc, 1.8f * sc, abs(dp.y)));\n"
"        rgb = mix(rgb, float3(0.42f, 0.50f, 0.62f), ch_m * 0.65f);\n"
"    }\n"
"    // Title-safe cyan border\n"
"    float mx = 64.0f * sc, my = 48.0f * sc;\n"
"    float bx = min(abs(pf.x - mx), abs(pf.x - (sz.x - mx)));\n"
"    float by = min(abs(pf.y - my), abs(pf.y - (sz.y - my)));\n"
"    if (pf.x >= mx - 2.0f * sc && pf.x <= sz.x - mx + 2.0f * sc && pf.y >= my - 2.0f * sc && pf.y <= sz.y - my + 2.0f * sc) {\n"
"        float bm = 1.0f - smoothstep(0.8f * sc, 2.2f * sc, min(bx, by));\n"
"        rgb = mix(rgb, float3(0.22f, 0.74f, 0.97f), bm * 0.75f);\n"
"    }\n"
"    // Bottom-right micro SMPTE 7-bar color reference strip\n"
"    float sb_w = 224.0f * sc, sb_h = 18.0f * sc;\n"
"    float sb_x = sz.x - mx - 24.0f * sc - sb_w, sb_y = sz.y - my - 26.0f * sc - sb_h;\n"
"    if (pf.x >= sb_x && pf.x < sb_x + sb_w && pf.y >= sb_y && pf.y < sb_y + sb_h) {\n"
"        uint bi = min(6u, uint(((pf.x - sb_x) / sb_w) * 7.0f));\n"
"        float3 bars[7] = {\n"
"            float3(0.75f, 0.75f, 0.75f), float3(0.75f, 0.75f, 0.00f), float3(0.00f, 0.75f, 0.75f),\n"
"            float3(0.00f, 0.75f, 0.00f), float3(0.75f, 0.00f, 0.75f), float3(0.75f, 0.00f, 0.00f),\n"
"            float3(0.00f, 0.00f, 0.75f)\n"
"        };\n"
"        rgb = bars[bi];\n"
"    }\n"
"    // Giant central CoreText vector countdown numeral (1..10)\n"
"    if (u.dw > 1u && u.dh > 1u) {\n"
"        uint slot = clamp(u.count_num, 1u, 10u) - 1u;\n"
"        float dx0 = cen.x - float(u.dw) * 0.5f, dy0 = cen.y - float(u.dh) * 0.5f;\n"
"        if (pf.x >= dx0 && pf.x < dx0 + float(u.dw) && pf.y >= dy0 && pf.y < dy0 + float(u.dh)) {\n"
"            float lx = (pf.x - dx0) / float(u.dw);\n"
"            float ly = (pf.y - dy0) / float(u.dh);\n"
"            float2 auv = float2((float(slot) + lx) / 10.0f, ly);\n"
"            rgb = blend_over_pm(rgb, digitAtlas.sample(samp, auv));\n"
"        }\n"
"    }\n"
"    // Top-left CoreText Title + Client pills\n"
"    float hx = mx + 24.0f * sc, hy = my + 20.0f * sc;\n"
"    if (u.tw > 1u && u.th > 1u && pf.x >= hx && pf.x < hx + float(u.tw) && pf.y >= hy && pf.y < hy + float(u.th)) {\n"
"        rgb = blend_over_pm(rgb, titleTex.sample(samp, (pf - float2(hx, hy)) / float2(float(u.tw), float(u.th))));\n"
"    }\n"
"    float cy0 = hy + float(u.th) + 10.0f * sc;\n"
"    if (u.cw > 1u && u.ch > 1u && pf.x >= hx && pf.x < hx + float(u.cw) && pf.y >= cy0 && pf.y < cy0 + float(u.ch)) {\n"
"        rgb = blend_over_pm(rgb, clientTex.sample(samp, (pf - float2(hx, cy0)) / float2(float(u.cw), float(u.ch))));\n"
"    }\n"
"    // Bottom-left technical spec badge\n"
"    float sy0 = sz.y - my - 20.0f * sc - float(u.sh);\n"
"    if (u.sw > 1u && u.sh > 1u && pf.x >= hx && pf.x < hx + float(u.sw) && pf.y >= sy0 && pf.y < sy0 + float(u.sh)) {\n"
"        rgb = blend_over_pm(rgb, specTex.sample(samp, (pf - float2(hx, sy0)) / float2(float(u.sw), float(u.sh))));\n"
"    }\n"
"    // Top-right 1-frame 2-POP badge\n"
"    if (u.is_2pop != 0u && u.pw > 1u && u.ph > 1u) {\n"
"        float px0 = sz.x - mx - 24.0f * sc - float(u.pw);\n"
"        if (pf.x >= px0 && pf.x < px0 + float(u.pw) && pf.y >= hy && pf.y < hy + float(u.ph)) {\n"
"            rgb = blend_over_pm(rgb, popTex.sample(samp, (pf - float2(px0, hy)) / float2(float(u.pw), float(u.ph))));\n"
"        }\n"
"    }\n"
"    return n_rgb_to_nv12(rgb, u.dst_2020 != 0u);\n"
"}\n"
"kernel void xum_slate_nv12(\n"
"    texture2d<float, access::sample> titleTex   [[texture(0)]],\n"
"    texture2d<float, access::sample> clientTex  [[texture(1)]],\n"
"    texture2d<float, access::sample> specTex    [[texture(2)]],\n"
"    texture2d<float, access::sample> popTex     [[texture(3)]],\n"
"    texture2d<float, access::sample> digitAtlas [[texture(4)]],\n"
"    texture2d<float, access::write>  dstY       [[texture(5)]],\n"
"    texture2d<float, access::write>  dstUV      [[texture(6)]],\n"
"    constant SlateUni &u [[buffer(0)]],\n"
"    uint2 gid [[thread_position_in_grid]]) {\n"
"    uint x0 = gid.x * 2u, y0 = gid.y * 2u;\n"
"    if (x0 >= u.dst_w || y0 >= u.dst_h) return;\n"
"    constexpr sampler samp(coord::normalized, address::clamp_to_edge, filter::linear);\n"
"    uint x1 = min(x0 + 1u, u.dst_w - 1u), y1 = min(y0 + 1u, u.dst_h - 1u);\n"
"    float3 p00 = eval_slate_px(x0, y0, titleTex, clientTex, specTex, popTex, digitAtlas, samp, u);\n"
"    float3 p10 = eval_slate_px(x1, y0, titleTex, clientTex, specTex, popTex, digitAtlas, samp, u);\n"
"    float3 p01 = eval_slate_px(x0, y1, titleTex, clientTex, specTex, popTex, digitAtlas, samp, u);\n"
"    float3 p11 = eval_slate_px(x1, y1, titleTex, clientTex, specTex, popTex, digitAtlas, samp, u);\n"
"    dstY.write(float4(p00.x, 0.0f, 0.0f, 1.0f), uint2(x0, y0));\n"
"    if (x0 + 1u < u.dst_w) dstY.write(float4(p10.x, 0.0f, 0.0f, 1.0f), uint2(x1, y0));\n"
"    if (y0 + 1u < u.dst_h) dstY.write(float4(p01.x, 0.0f, 0.0f, 1.0f), uint2(x0, y1));\n"
"    if (x0 + 1u < u.dst_w && y0 + 1u < u.dst_h) dstY.write(float4(p11.x, 0.0f, 0.0f, 1.0f), uint2(x1, y1));\n"
"    float2 avg = (p00.yz + p10.yz + p01.yz + p11.yz) * 0.25f;\n"
"    dstUV.write(float4(avg.x, avg.y, 0.0f, 1.0f), gid);\n"
"}\n";

typedef struct {
    int32_t dst_codec, dst_w, dst_h, timescale, bitrate_bps, gop;
    float quality;
    int dst_hdr; // 0=SDR BT.709 NV12, 1=HDR10 PQ BT.2020 P010, 2=HLG BT.2020 P010

    // Reusable zero-copy VideoToolbox NV12/P010 decoder for `reverse` & `timeline`
    CMVideoFormatDescriptionRef src_fmt;
    VTDecompressionSessionRef src_dec;
    float src_ar;
    int src_p010;
    XumNleFrame *q;
    int q_len, q_cap, reorder_depth, src_flushed, inflight_held, burst_mode;
    pthread_mutex_t dec_lock;
    pthread_cond_t dec_cond;
    dispatch_semaphore_t dec_sem;

    // Resident current NV12/P010 frame + rolling transition tail rings (O(transition) IOSurfaces!)
    CVPixelBufferRef curr_pb;
    CVPixelBufferRef *tail_pbs;
    float *tail_ars;
    int *tail_p010;
    int tail_len, tail_cap;
    CVPixelBufferRef *next_tail_pbs;
    float *next_tail_ars;
    int *next_tail_p010;
    int next_tail_len, next_tail_cap;

    // Metal GPU state (cached PSOs)
    id<MTLDevice> mtl_device;
    id<MTLCommandQueue> mtl_queue;
    id<MTLComputePipelineState> pso_comp;
    id<MTLComputePipelineState> pso_slate;
    id<MTLTexture> dummy_y, dummy_uv, dummy_rgba;
    // Slate CoreText vector textures
    id<MTLTexture> slate_title, slate_client, slate_spec, slate_pop, slate_digits;
    XumSlateUni slate_uni;

    CVMetalTextureCacheRef tex_cache;
    CVPixelBufferPoolRef dst_pool;
    VTCompressionSessionRef enc_session;
    dispatch_queue_t enc_serial_q;
    dispatch_semaphore_t in_flight_sem;

    FILE *out_fp;
    int64_t out_offset;
    uint8_t *extradata;
    int32_t extradata_len;
    XumNleSample *samples;
    int64_t sample_count, sample_cap;
    pthread_mutex_t out_lock;

    int64_t frames_rendered;
    int64_t zero_copy_frames;
    int32_t last_err;
} XumNlePipe;

static void nle_dec_cb(void *refCon, void *sourceFrameRefCon, OSStatus status,
                       VTDecodeInfoFlags infoFlags, CVImageBufferRef imageBuffer,
                       CMTime pts, CMTime duration) {
    (void)sourceFrameRefCon; (void)infoFlags; (void)duration;
    XumNlePipe *n = (XumNlePipe *)refCon;
    if (!n) return;
    if (status != noErr || !imageBuffer) {
        if (!n->burst_mode) {
            pthread_mutex_lock(&n->dec_lock);
            if (n->inflight_held > 0) n->inflight_held--;
            pthread_mutex_unlock(&n->dec_lock);
            dispatch_semaphore_signal(n->dec_sem);
        }
        return;
    }
    CVPixelBufferRef pb = (CVPixelBufferRef)imageBuffer;
    CVPixelBufferRetain(pb);
    int64_t pts_v = CMTIME_IS_VALID(pts) ? pts.value : 0;
    pthread_mutex_lock(&n->dec_lock);
    if (n->q_len >= n->q_cap) {
        int ncap = (n->q_cap == 0) ? 64 : (n->q_cap * 2);
        XumNleFrame *nq = (XumNleFrame *)realloc(n->q, (size_t)ncap * sizeof(XumNleFrame));
        if (nq) { n->q = nq; n->q_cap = ncap; }
    }
    if (n->q_len < n->q_cap) {
        n->q[n->q_len++] = (XumNleFrame){ .pb = pb, .pts = pts_v };
        pthread_cond_signal(&n->dec_cond);
    } else {
        CVPixelBufferRelease(pb);
        if (!n->burst_mode) {
            if (n->inflight_held > 0) n->inflight_held--;
            dispatch_semaphore_signal(n->dec_sem);
        }
    }
    pthread_mutex_unlock(&n->dec_lock);
}

static void nle_enc_cb(void *refCon, void *sourceFrameRefCon, OSStatus status,
                       VTEncodeInfoFlags infoFlags, CMSampleBufferRef sbuf) {
    (void)sourceFrameRefCon; (void)infoFlags;
    XumNlePipe *n = (XumNlePipe *)refCon;
    if (!n || status != noErr || !sbuf) {
        if (n && status != noErr) n->last_err = (int32_t)status;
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

    pthread_mutex_lock(&n->out_lock);
    if (!n->extradata && n->dst_codec != XUM_CODEC_PRORES) {
        CMFormatDescriptionRef fd = CMSampleBufferGetFormatDescription(sbuf);
        if (fd) {
            CFDictionaryRef exts = (CFDictionaryRef)CMFormatDescriptionGetExtension(
                fd, kCMFormatDescriptionExtension_SampleDescriptionExtensionAtoms);
            if (exts) {
                CFStringRef key = (n->dst_codec == XUM_CODEC_HEVC) ? CFSTR("hvcC") : CFSTR("avcC");
                CFDataRef cfg = (CFDataRef)CFDictionaryGetValue(exts, key);
                if (cfg) {
                    CFIndex clen = CFDataGetLength(cfg);
                    n->extradata = (uint8_t *)malloc((size_t)clen);
                    if (n->extradata) {
                        memcpy(n->extradata, CFDataGetBytePtr(cfg), (size_t)clen);
                        n->extradata_len = (int32_t)clen;
                    }
                }
            }
        }
    }
    uint8_t *tmp = (uint8_t *)malloc(total_len);
    if (tmp && CMBlockBufferCopyDataBytes(bb, 0, total_len, tmp) == kCMBlockBufferNoErr) {
        int64_t off = n->out_offset;
        if (n->out_fp && fwrite(tmp, 1, total_len, n->out_fp) == total_len) {
            n->out_offset += (int64_t)total_len;
            CMTime pts = CMSampleBufferGetPresentationTimeStamp(sbuf);
            CMTime dts = CMSampleBufferGetDecodeTimeStamp(sbuf);
            CMTime dur = CMSampleBufferGetDuration(sbuf);
            int64_t pts_v = CMTIME_IS_VALID(pts) ? pts.value : 0;
            int64_t dts_v = CMTIME_IS_VALID(dts) ? dts.value : pts_v;
            int64_t dur_v = CMTIME_IS_VALID(dur) ? dur.value : 0;
            if (n->sample_count >= n->sample_cap) {
                int64_t ncap = (n->sample_cap == 0) ? 256 : (n->sample_cap * 2);
                XumNleSample *ns = (XumNleSample *)realloc(n->samples, (size_t)ncap * sizeof(XumNleSample));
                if (ns) { n->samples = ns; n->sample_cap = ncap; }
            }
            if (n->sample_count < n->sample_cap) {
                n->samples[n->sample_count++] = (XumNleSample){
                    .offset = off, .size = (int64_t)total_len,
                    .pts = pts_v, .dts = dts_v, .duration = dur_v, .is_key = is_key
                };
            }
        }
    }
    free(tmp);
    pthread_mutex_unlock(&n->out_lock);
}

static id<MTLTexture> nle_make_dummy(id<MTLDevice> dev, MTLPixelFormat fmt) {
    MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:fmt width:1 height:1 mipmapped:NO];
    td.usage = MTLTextureUsageShaderRead;
    td.storageMode = MTLStorageModeShared;
    id<MTLTexture> t = [dev newTextureWithDescriptor:td];
    uint8_t z[4] = {16, 128, 128, 0};
    [t replaceRegion:MTLRegionMake2D(0, 0, 1, 1) mipmapLevel:0 withBytes:z bytesPerRow:4];
    return t;
}

// Pre-bake 10 giant crisp bold CoreText vector countdown numerals ("1".."10") into one horizontal atlas ONCE!
static id<MTLTexture> render_slate_digit_atlas(id<MTLDevice> dev, int dst_h, uint32_t *out_cw, uint32_t *out_ch) {
    int ch = (int)(dst_h * 0.44);
    if (ch < 96) ch = 96;
    if (ch > 640) ch = 640;
    int cw = (ch * 72) / 100;
    int aw = cw * 10;
    int ah = ch;
    uint8_t *px = (uint8_t *)calloc((size_t)aw * (size_t)ah * 4, 1);
    if (!px) return nil;

    CGColorSpaceRef cs = CGColorSpaceCreateDeviceRGB();
    CGContextRef ctx = CGBitmapContextCreate(px, (size_t)aw, (size_t)ah, 8, (size_t)aw * 4, cs,
                                             kCGImageAlphaPremultipliedLast | kCGBitmapByteOrder32Big);
    CGColorSpaceRelease(cs);
    if (!ctx) { free(px); return nil; }
    CGContextSetAllowsAntialiasing(ctx, true);
    CGContextSetShouldAntialias(ctx, true);
    CGContextSetShouldSmoothFonts(ctx, true);

    CGFloat font_sz = (CGFloat)ch * 0.68;
    CTFontRef font = CTFontCreateWithName(CFSTR("HelveticaNeue-Bold"), font_sz, NULL);
    if (!font) font = CTFontCreateWithName(CFSTR("Helvetica-Bold"), font_sz, NULL);
    CGColorRef white = CGColorCreateGenericRGB(0.97, 0.98, 1.0, 1.0);
    CGColorRef shadow = CGColorCreateGenericRGB(0.0, 0.0, 0.0, 0.65);

    for (int i = 0; i < 10; i++) {
        char buf[8];
        snprintf(buf, sizeof(buf), "%d", i + 1);
        CFStringRef str = CFStringCreateWithCString(kCFAllocatorDefault, buf, kCFStringEncodingUTF8);
        NSDictionary *attrs = @{
            (__bridge NSString *)kCTFontAttributeName : (__bridge id)font,
            (__bridge NSString *)kCTForegroundColorAttributeName : (__bridge id)white
        };
        CFAttributedStringRef astr = CFAttributedStringCreate(kCFAllocatorDefault, str, (__bridge CFDictionaryRef)attrs);
        CTLineRef line = CTLineCreateWithAttributedString(astr);
        CGFloat asc = 0, desc = 0, lead = 0;
        double lw = CTLineGetTypographicBounds(line, &asc, &desc, &lead);
        CGFloat gx = (CGFloat)(i * cw) + ((CGFloat)cw - (CGFloat)lw) * 0.5;
        CGFloat gy = ((CGFloat)ah - (asc + desc)) * 0.5 + desc;
        CGContextSaveGState(ctx);
        CGContextSetShadowWithColor(ctx, CGSizeMake(0.0, -(CGFloat)ch * 0.02), (CGFloat)ch * 0.04, shadow);
        CGContextSetTextPosition(ctx, gx, gy);
        CTLineDraw(line, ctx);
        CGContextRestoreGState(ctx);
        CFRelease(line);
        CFRelease(astr);
        CFRelease(str);
    }
    CGColorRelease(white);
    CGColorRelease(shadow);
    if (font) CFRelease(font);
    CGContextRelease(ctx);

    MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm
                                                                                  width:(NSUInteger)aw height:(NSUInteger)ah mipmapped:NO];
    td.usage = MTLTextureUsageShaderRead;
    td.storageMode = MTLStorageModeShared;
    id<MTLTexture> tex = [dev newTextureWithDescriptor:td];
    [tex replaceRegion:MTLRegionMake2D(0, 0, (NSUInteger)aw, (NSUInteger)ah) mipmapLevel:0 withBytes:px bytesPerRow:(NSUInteger)aw * 4];
    free(px);
    if (out_cw) *out_cw = (uint32_t)cw;
    if (out_ch) *out_ch = (uint32_t)ah;
    return tex;
}

static void nle_close_src_locked(XumNlePipe *n) {
    if (n->src_dec) {
        VTDecompressionSessionInvalidate(n->src_dec);
        CFRelease(n->src_dec);
        n->src_dec = NULL;
    }
    if (n->src_fmt) { CFRelease(n->src_fmt); n->src_fmt = NULL; }
    pthread_mutex_lock(&n->dec_lock);
    for (int i = 0; i < n->q_len; i++) if (n->q[i].pb) CVPixelBufferRelease(n->q[i].pb);
    n->q_len = 0;
    n->src_flushed = 0;
    while (n->inflight_held > 0) {
        n->inflight_held--;
        if (n->dec_sem) dispatch_semaphore_signal(n->dec_sem);
    }
    pthread_mutex_unlock(&n->dec_lock);
    if (n->curr_pb) { CVPixelBufferRelease(n->curr_pb); n->curr_pb = NULL; }
}

static int64_t nle_submit_comp(XumNlePipe *n, CVPixelBufferRef pbA, float arA, int p010A,
                               CVPixelBufferRef pbB, float arB, int p010B,
                               uint32_t mode, float t, int64_t out_pts, int64_t out_dur) {
    if (!n || !pbB) return -1;
    @autoreleasepool {
        dispatch_semaphore_wait(n->in_flight_sem, DISPATCH_TIME_FOREVER);
        CVPixelBufferRef dstPB = NULL;
        if (CVPixelBufferPoolCreatePixelBuffer(kCFAllocatorDefault, n->dst_pool, &dstPB) != kCVReturnSuccess || !dstPB) {
            dispatch_semaphore_signal(n->in_flight_sem);
            return -2;
        }
        CVPixelBufferRef holdA = pbA ? CVPixelBufferRetain(pbA) : NULL;
        CVPixelBufferRef holdB = CVPixelBufferRetain(pbB);
        CVMetalTextureRef aYRef = NULL, aUVRef = NULL, bYRef = NULL, bUVRef = NULL;
        CVMetalTextureRef dYRef = NULL, dUVRef = NULL;
        uint32_t dw = (uint32_t)n->dst_w, dh = (uint32_t)n->dst_h;

        MTLPixelFormat ayf  = p010A ? MTLPixelFormatR16Unorm  : MTLPixelFormatR8Unorm;
        MTLPixelFormat auvf = p010A ? MTLPixelFormatRG16Unorm : MTLPixelFormatRG8Unorm;
        MTLPixelFormat byf  = p010B ? MTLPixelFormatR16Unorm  : MTLPixelFormatR8Unorm;
        MTLPixelFormat buvf = p010B ? MTLPixelFormatRG16Unorm : MTLPixelFormatRG8Unorm;
        MTLPixelFormat dyf  = (n->dst_hdr > 0) ? MTLPixelFormatR16Unorm  : MTLPixelFormatR8Unorm;
        MTLPixelFormat duvf = (n->dst_hdr > 0) ? MTLPixelFormatRG16Unorm : MTLPixelFormatRG8Unorm;

        id<MTLTexture> tAY = n->dummy_y, tAUV = n->dummy_uv;
        if (holdA) {
            CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, n->tex_cache, holdA, NULL, ayf,
                CVPixelBufferGetWidthOfPlane(holdA, 0), CVPixelBufferGetHeightOfPlane(holdA, 0), 0, &aYRef);
            CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, n->tex_cache, holdA, NULL, auvf,
                CVPixelBufferGetWidthOfPlane(holdA, 1), CVPixelBufferGetHeightOfPlane(holdA, 1), 1, &aUVRef);
            if (aYRef) tAY = CVMetalTextureGetTexture(aYRef);
            if (aUVRef) tAUV = CVMetalTextureGetTexture(aUVRef);
        }
        CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, n->tex_cache, holdB, NULL, byf,
            CVPixelBufferGetWidthOfPlane(holdB, 0), CVPixelBufferGetHeightOfPlane(holdB, 0), 0, &bYRef);
        CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, n->tex_cache, holdB, NULL, buvf,
            CVPixelBufferGetWidthOfPlane(holdB, 1), CVPixelBufferGetHeightOfPlane(holdB, 1), 1, &bUVRef);
        id<MTLTexture> tBY = bYRef ? CVMetalTextureGetTexture(bYRef) : n->dummy_y;
        id<MTLTexture> tBUV = bUVRef ? CVMetalTextureGetTexture(bUVRef) : n->dummy_uv;

        if (CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, n->tex_cache, dstPB, NULL, dyf, dw, dh, 0, &dYRef) != kCVReturnSuccess ||
            CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, n->tex_cache, dstPB, NULL, duvf, dw / 2, dh / 2, 1, &dUVRef) != kCVReturnSuccess) {
            if (aYRef) CFRelease(aYRef); if (aUVRef) CFRelease(aUVRef);
            if (bYRef) CFRelease(bYRef); if (bUVRef) CFRelease(bUVRef);
            if (dYRef) CFRelease(dYRef); if (dUVRef) CFRelease(dUVRef);
            if (holdA) CVPixelBufferRelease(holdA);
            CVPixelBufferRelease(holdB);
            CVPixelBufferRelease(dstPB);
            dispatch_semaphore_signal(n->in_flight_sem);
            return -3;
        }

        uint32_t uflags = (p010A ? 1u : 0u) | (p010B ? 2u : 0u) | ((n->dst_hdr > 0) ? 4u : 0u);
        XumNleCompUni uni = {
            .dst_w = dw, .dst_h = dh, .mode = mode, .has_a = holdA ? 1u : 0u,
            .t = t, .ar_a = arA, .ar_b = arB, .flags = uflags
        };
        id<MTLCommandBuffer> cmd = [n->mtl_queue commandBuffer];
        id<MTLComputeCommandEncoder> enc = [cmd computeCommandEncoder];
        [enc setComputePipelineState:n->pso_comp];
        [enc setTexture:tAY atIndex:0];
        [enc setTexture:tAUV atIndex:1];
        [enc setTexture:tBY atIndex:2];
        [enc setTexture:tBUV atIndex:3];
        [enc setTexture:CVMetalTextureGetTexture(dYRef) atIndex:4];
        [enc setTexture:CVMetalTextureGetTexture(dUVRef) atIndex:5];
        [enc setBytes:&uni length:sizeof(uni) atIndex:0];
        [enc dispatchThreads:MTLSizeMake((dw + 1) / 2, (dh + 1) / 2, 1) threadsPerThreadgroup:MTLSizeMake(16, 16, 1)];
        [enc endEncoding];

        [cmd addCompletedHandler:^(id<MTLCommandBuffer> cb) {
            if (aYRef) CFRelease(aYRef); if (aUVRef) CFRelease(aUVRef);
            if (bYRef) CFRelease(bYRef); if (bUVRef) CFRelease(bUVRef);
            if (dYRef) CFRelease(dYRef); if (dUVRef) CFRelease(dUVRef);
            if (holdA) CVPixelBufferRelease(holdA);
            CVPixelBufferRelease(holdB);
            if (cb.status != MTLCommandBufferStatusCompleted) {
                n->last_err = -11;
                CVPixelBufferRelease(dstPB);
                dispatch_semaphore_signal(n->in_flight_sem);
                return;
            }
            dispatch_async(n->enc_serial_q, ^{
                n->frames_rendered++;
                n->zero_copy_frames++;
                CMTime cm_pts = CMTimeMake(out_pts, n->timescale);
                CMTime cm_dur = (out_dur > 0) ? CMTimeMake(out_dur, n->timescale) : kCMTimeInvalid;
                VTEncodeInfoFlags efl = 0;
                OSStatus est = VTCompressionSessionEncodeFrame(n->enc_session, dstPB, cm_pts, cm_dur, NULL, NULL, &efl);
                if (est != noErr) n->last_err = (int32_t)est;
                CVPixelBufferRelease(dstPB);
                dispatch_semaphore_signal(n->in_flight_sem);
            });
        }];
        [cmd commit];
        return (int64_t)n->last_err;
    }
}

void *xum_nle_create(int64_t dst_codec, int64_t w, int64_t h, int64_t timescale,
                     int64_t bitrate_bps, int64_t gop, double quality, const char *out_path) {
    @autoreleasepool {
        if (w <= 0 || h <= 0 || !out_path) return NULL;
        id<MTLDevice> dev = MTLCreateSystemDefaultDevice();
        if (!dev) return NULL;
        XumNlePipe *n = (XumNlePipe *)calloc(1, sizeof(XumNlePipe));
        if (!n) return NULL;
        n->dst_hdr = (int)((dst_codec >> 8) & 3);
        n->dst_codec = (int32_t)(dst_codec & 0xFF);
        n->dst_w = (int32_t)w;
        n->dst_h = (int32_t)h;
        n->timescale = (timescale > 0) ? (int32_t)timescale : 30000;
        n->bitrate_bps = (int32_t)bitrate_bps;
        n->gop = (gop > 0) ? (int32_t)gop : 60;
        n->quality = (float)quality;
        n->src_ar = (float)w / (float)h;
        pthread_mutex_init(&n->dec_lock, NULL);
        pthread_cond_init(&n->dec_cond, NULL);
        pthread_mutex_init(&n->out_lock, NULL);
        // Large semaphore allows full O(1-GOP) decode (up to 128 frames in a single GOP) without deadlocking!
        n->dec_sem = dispatch_semaphore_create(256);

        n->out_fp = fopen(out_path, "wb");
        if (!n->out_fp) { free(n); return NULL; }
        setvbuf(n->out_fp, NULL, _IOFBF, 1024 * 1024);

        n->mtl_device = dev;
        n->mtl_queue = [dev newCommandQueue];
        int64_t msl_len = (int64_t)strlen(XUM_NLE_MSL);
        char err_buf[256] = {0};
        n->pso_comp = xum_compile_cached_pso(dev, XUM_NLE_MSL, msl_len, "xum_nle_comp_nv12", err_buf, sizeof(err_buf));
        n->pso_slate = xum_compile_cached_pso(dev, XUM_NLE_MSL, msl_len, "xum_slate_nv12", err_buf, sizeof(err_buf));
        if (!n->pso_comp || !n->pso_slate) { fclose(n->out_fp); free(n); return NULL; }

        n->dummy_y = nle_make_dummy(dev, MTLPixelFormatR8Unorm);
        n->dummy_uv = nle_make_dummy(dev, MTLPixelFormatRG8Unorm);
        n->dummy_rgba = nle_make_dummy(dev, MTLPixelFormatRGBA8Unorm);

        if (CVMetalTextureCacheCreate(kCFAllocatorDefault, NULL, dev, NULL, &n->tex_cache) != kCVReturnSuccess) {
            fclose(n->out_fp); free(n); return NULL;
        }
        OSType dst_cv_fmt = (n->dst_hdr > 0) ? kCVPixelFormatType_420YpCbCr10BiPlanarVideoRange
                                             : kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange;
        NSDictionary *pa = @{
            (__bridge NSString *)kCVPixelBufferPixelFormatTypeKey : @(dst_cv_fmt),
            (__bridge NSString *)kCVPixelBufferWidthKey : @(n->dst_w),
            (__bridge NSString *)kCVPixelBufferHeightKey : @(n->dst_h),
            (__bridge NSString *)kCVPixelBufferIOSurfacePropertiesKey : @{},
            (__bridge NSString *)kCVPixelBufferMetalCompatibilityKey : @YES
        };
        if (CVPixelBufferPoolCreate(kCFAllocatorDefault, NULL, (__bridge CFDictionaryRef)pa, &n->dst_pool) != kCVReturnSuccess) {
            CFRelease(n->tex_cache); fclose(n->out_fp); free(n); return NULL;
        }

        CMVideoCodecType ctype = kCMVideoCodecType_HEVC;
        if (n->dst_codec == XUM_CODEC_H264) ctype = kCMVideoCodecType_H264;
        else if (n->dst_codec == XUM_CODEC_PRORES) ctype = kCMVideoCodecType_AppleProRes422;
        NSDictionary *espec = @{ (__bridge NSString *)kVTVideoEncoderSpecification_EnableHardwareAcceleratedVideoEncoder : @YES };
        if (VTCompressionSessionCreate(kCFAllocatorDefault, n->dst_w, n->dst_h, ctype,
                                       (__bridge CFDictionaryRef)espec, NULL, NULL,
                                       nle_enc_cb, n, &n->enc_session) != noErr || !n->enc_session) {
            CVPixelBufferPoolRelease(n->dst_pool); CFRelease(n->tex_cache);
            fclose(n->out_fp); free(n); return NULL;
        }
        VTSessionSetProperty(n->enc_session, kVTCompressionPropertyKey_RealTime, kCFBooleanFalse);
        VTSessionSetProperty(n->enc_session, kVTCompressionPropertyKey_AllowFrameReordering, kCFBooleanFalse);
        VTSessionSetProperty(n->enc_session, kVTCompressionPropertyKey_MaxKeyFrameInterval, (__bridge CFTypeRef)@(n->gop));
        if (n->dst_codec != XUM_CODEC_PRORES) {
            if (n->bitrate_bps > 0) {
                VTSessionSetProperty(n->enc_session, kVTCompressionPropertyKey_AverageBitRate, (__bridge CFTypeRef)@(n->bitrate_bps));
            } else {
                float q = (n->quality > 0.05f && n->quality <= 1.0f) ? n->quality : 0.72f;
                VTSessionSetProperty(n->enc_session, kVTCompressionPropertyKey_Quality, (__bridge CFTypeRef)@(q));
            }
        }
        if (n->dst_codec == XUM_CODEC_HEVC && n->dst_hdr > 0) {
            VTSessionSetProperty(n->enc_session, kVTCompressionPropertyKey_ProfileLevel, kVTProfileLevel_HEVC_Main10_AutoLevel);
        }
        if (n->dst_hdr > 0) {
            VTSessionSetProperty(n->enc_session, kVTCompressionPropertyKey_ColorPrimaries, kCVImageBufferColorPrimaries_ITU_R_2020);
            VTSessionSetProperty(n->enc_session, kVTCompressionPropertyKey_TransferFunction,
                                 (n->dst_hdr == 2) ? kCVImageBufferTransferFunction_ITU_R_2100_HLG
                                                   : kCVImageBufferTransferFunction_SMPTE_ST_2084_PQ);
            VTSessionSetProperty(n->enc_session, kVTCompressionPropertyKey_YCbCrMatrix, kCVImageBufferYCbCrMatrix_ITU_R_2020);
        } else {
            VTSessionSetProperty(n->enc_session, kVTCompressionPropertyKey_ColorPrimaries, kCVImageBufferColorPrimaries_ITU_R_709_2);
            VTSessionSetProperty(n->enc_session, kVTCompressionPropertyKey_TransferFunction, kCVImageBufferTransferFunction_ITU_R_709_2);
            VTSessionSetProperty(n->enc_session, kVTCompressionPropertyKey_YCbCrMatrix, kCVImageBufferYCbCrMatrix_ITU_R_709_2);
        }
        VTCompressionSessionPrepareToEncodeFrames(n->enc_session);
        n->enc_serial_q = dispatch_queue_create("xum.nle.enc", DISPATCH_QUEUE_SERIAL);
        n->in_flight_sem = dispatch_semaphore_create(6);
        return (void *)n;
    }
}

// --- A. Zero-Copy Procedural Broadcast Slate + CoreText CJK/Vector HUD ---

int64_t xum_nle_set_slate_hud(void *handle, const char *title, const char *client, const char *spec_line) {
    XumNlePipe *n = (XumNlePipe *)handle;
    if (!n || !n->mtl_device) return -1;
    @autoreleasepool {
        memset(&n->slate_uni, 0, sizeof(n->slate_uni));
        n->slate_uni.dst_w = (uint32_t)n->dst_w;
        n->slate_uni.dst_h = (uint32_t)n->dst_h;
        n->slate_title = (title && title[0]) ?
            render_dual_badge_texture(n->mtl_device, title, n->dst_h, 0.22, 0.74, 0.97, 1, &n->slate_uni.tw, &n->slate_uni.th) : nil;
        n->slate_client = (client && client[0]) ?
            render_dual_badge_texture(n->mtl_device, client, n->dst_h, 0.58, 0.64, 0.72, 0, &n->slate_uni.cw, &n->slate_uni.ch) : nil;
        n->slate_spec = (spec_line && spec_line[0]) ?
            render_dual_badge_texture(n->mtl_device, spec_line, n->dst_h, 0.98, 0.80, 0.08, 0, &n->slate_uni.sw, &n->slate_uni.sh) : nil;
        n->slate_pop = render_dual_badge_texture(n->mtl_device, "2-POP 1KHZ", n->dst_h, 0.98, 0.80, 0.08, 0, &n->slate_uni.pw, &n->slate_uni.ph);
        n->slate_digits = render_slate_digit_atlas(n->mtl_device, n->dst_h, &n->slate_uni.dw, &n->slate_uni.dh);
        return 0;
    }
}

int64_t xum_nle_render_slate(void *handle, int64_t count_num, double frac, int64_t is_2pop,
                             int64_t out_pts, int64_t out_dur) {
    XumNlePipe *n = (XumNlePipe *)handle;
    if (!n) return -1;
    @autoreleasepool {
        dispatch_semaphore_wait(n->in_flight_sem, DISPATCH_TIME_FOREVER);
        CVPixelBufferRef dstPB = NULL;
        if (CVPixelBufferPoolCreatePixelBuffer(kCFAllocatorDefault, n->dst_pool, &dstPB) != kCVReturnSuccess || !dstPB) {
            dispatch_semaphore_signal(n->in_flight_sem);
            return -2;
        }
        CVMetalTextureRef dYRef = NULL, dUVRef = NULL;
        uint32_t dw = (uint32_t)n->dst_w, dh = (uint32_t)n->dst_h;
        MTLPixelFormat dyf  = (n->dst_hdr > 0) ? MTLPixelFormatR16Unorm  : MTLPixelFormatR8Unorm;
        MTLPixelFormat duvf = (n->dst_hdr > 0) ? MTLPixelFormatRG16Unorm : MTLPixelFormatRG8Unorm;
        if (CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, n->tex_cache, dstPB, NULL, dyf, dw, dh, 0, &dYRef) != kCVReturnSuccess ||
            CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, n->tex_cache, dstPB, NULL, duvf, dw / 2, dh / 2, 1, &dUVRef) != kCVReturnSuccess) {
            if (dYRef) CFRelease(dYRef); if (dUVRef) CFRelease(dUVRef);
            CVPixelBufferRelease(dstPB);
            dispatch_semaphore_signal(n->in_flight_sem);
            return -3;
        }
        XumSlateUni uni = n->slate_uni;
        uni.count_num = (uint32_t)(count_num < 1 ? 1 : (count_num > 10 ? 10 : count_num));
        uni.is_2pop = is_2pop ? 1u : 0u;
        uni.frac = (float)frac;
        uni.pad0 = (n->dst_hdr > 0) ? 1u : 0u;

        id<MTLCommandBuffer> cmd = [n->mtl_queue commandBuffer];
        id<MTLComputeCommandEncoder> enc = [cmd computeCommandEncoder];
        [enc setComputePipelineState:n->pso_slate];
        [enc setTexture:(n->slate_title ? n->slate_title : n->dummy_rgba) atIndex:0];
        [enc setTexture:(n->slate_client ? n->slate_client : n->dummy_rgba) atIndex:1];
        [enc setTexture:(n->slate_spec ? n->slate_spec : n->dummy_rgba) atIndex:2];
        [enc setTexture:(n->slate_pop ? n->slate_pop : n->dummy_rgba) atIndex:3];
        [enc setTexture:(n->slate_digits ? n->slate_digits : n->dummy_rgba) atIndex:4];
        [enc setTexture:CVMetalTextureGetTexture(dYRef) atIndex:5];
        [enc setTexture:CVMetalTextureGetTexture(dUVRef) atIndex:6];
        [enc setBytes:&uni length:sizeof(uni) atIndex:0];
        [enc dispatchThreads:MTLSizeMake((dw + 1) / 2, (dh + 1) / 2, 1) threadsPerThreadgroup:MTLSizeMake(16, 16, 1)];
        [enc endEncoding];

        [cmd addCompletedHandler:^(id<MTLCommandBuffer> cb) {
            if (dYRef) CFRelease(dYRef); if (dUVRef) CFRelease(dUVRef);
            if (cb.status != MTLCommandBufferStatusCompleted) {
                n->last_err = -11;
                CVPixelBufferRelease(dstPB);
                dispatch_semaphore_signal(n->in_flight_sem);
                return;
            }
            dispatch_async(n->enc_serial_q, ^{
                n->frames_rendered++;
                n->zero_copy_frames++;
                CMTime cm_pts = CMTimeMake(out_pts, n->timescale);
                CMTime cm_dur = (out_dur > 0) ? CMTimeMake(out_dur, n->timescale) : kCMTimeInvalid;
                VTEncodeInfoFlags efl = 0;
                OSStatus est = VTCompressionSessionEncodeFrame(n->enc_session, dstPB, cm_pts, cm_dur, NULL, NULL, &efl);
                if (est != noErr) n->last_err = (int32_t)est;
                CVPixelBufferRelease(dstPB);
                dispatch_semaphore_signal(n->in_flight_sem);
            });
        }];
        [cmd commit];
        return (int64_t)n->last_err;
    }
}

// --- B. Zero-Copy NV12 Source Decoder + O(1-GOP) Reverse + Streaming Multi-Clip NLE ---

int64_t xum_nle_open_src(void *handle, int64_t codec, int64_t w, int64_t h,
                         const uint8_t *ed, int64_t ed_len, int64_t has_bf) {
    XumNlePipe *n = (XumNlePipe *)handle;
    if (!n) return -1;
    @autoreleasepool {
        nle_close_src_locked(n);
        n->src_ar = (w > 0 && h > 0) ? ((float)w / (float)h) : ((float)n->dst_w / (float)n->dst_h);
        // Bit 0 = source has B-frames; Bit 1 = burst_mode (unbounded GOP decode for `xum reverse`, no 256-frame semaphore cap!)
        n->reorder_depth = (has_bf & 1) ? 5 : 0;
        n->burst_mode = (has_bf & 2) ? 1 : 0;
        n->src_p010 = (int)((codec >> 8) & 1);
        int32_t raw_codec = (int32_t)(codec & 0xFF);
        n->src_fmt = make_format_desc(raw_codec, (int32_t)w, (int32_t)h, ed, (int32_t)ed_len);
        if (!n->src_fmt) return -2;
        OSType src_cv_fmt = n->src_p010 ? kCVPixelFormatType_420YpCbCr10BiPlanarVideoRange
                                        : kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange;
        NSDictionary *dspec = @{ (__bridge NSString *)kVTVideoDecoderSpecification_EnableHardwareAcceleratedVideoDecoder : @YES };
        NSDictionary *ddst = @{
            (__bridge NSString *)kCVPixelBufferPixelFormatTypeKey : @(src_cv_fmt),
            (__bridge NSString *)kCVPixelBufferIOSurfacePropertiesKey : @{},
            (__bridge NSString *)kCVPixelBufferMetalCompatibilityKey : @YES
        };
        VTDecompressionOutputCallbackRecord dcb = { nle_dec_cb, n };
        if (VTDecompressionSessionCreate(kCFAllocatorDefault, n->src_fmt, (__bridge CFDictionaryRef)dspec,
                                         (__bridge CFDictionaryRef)ddst, &dcb, &n->src_dec) != noErr || !n->src_dec) {
            CFRelease(n->src_fmt); n->src_fmt = NULL;
            return -3;
        }
        VTSessionSetProperty(n->src_dec, kVTDecompressionPropertyKey_RealTime, kCFBooleanFalse);
        return 0;
    }
}

int64_t xum_nle_feed_src(void *handle, const uint8_t *pkt, int64_t sz,
                         int64_t pts, int64_t dts, int64_t dur, int64_t ts) {
    XumNlePipe *n = (XumNlePipe *)handle;
    if (!n || !n->src_dec || !pkt || sz <= 0) return -1;
    if (!n->burst_mode) {
        dispatch_semaphore_wait(n->dec_sem, DISPATCH_TIME_FOREVER);
        pthread_mutex_lock(&n->dec_lock);
        n->inflight_held++;
        pthread_mutex_unlock(&n->dec_lock);
    }

    CMBlockBufferRef bb = NULL;
    if (CMBlockBufferCreateWithMemoryBlock(kCFAllocatorDefault, NULL, (size_t)sz, kCFAllocatorDefault, NULL, 0, (size_t)sz, 0, &bb) != kCMBlockBufferNoErr || !bb) {
        if (!n->burst_mode) {
            pthread_mutex_lock(&n->dec_lock); if (n->inflight_held > 0) n->inflight_held--; pthread_mutex_unlock(&n->dec_lock);
            dispatch_semaphore_signal(n->dec_sem);
        }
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
    OSStatus st = CMSampleBufferCreateReady(kCFAllocatorDefault, bb, n->src_fmt, 1, 1, &timing, 1, &sample_sz, &sbuf);
    CFRelease(bb);
    if (st != noErr || !sbuf) {
        if (!n->burst_mode) {
            pthread_mutex_lock(&n->dec_lock); if (n->inflight_held > 0) n->inflight_held--; pthread_mutex_unlock(&n->dec_lock);
            dispatch_semaphore_signal(n->dec_sem);
        }
        return -3;
    }
    VTDecodeFrameFlags fl = kVTDecodeFrame_EnableAsynchronousDecompression | kVTDecodeFrame_EnableTemporalProcessing;
    VTDecodeInfoFlags ofl = 0;
    st = VTDecompressionSessionDecodeFrame(n->src_dec, sbuf, fl, NULL, &ofl);
    CFRelease(sbuf);
    if (st != noErr) {
        if (!n->burst_mode) {
            pthread_mutex_lock(&n->dec_lock); if (n->inflight_held > 0) n->inflight_held--; pthread_mutex_unlock(&n->dec_lock);
            dispatch_semaphore_signal(n->dec_sem);
        }
        return (int64_t)st;
    }
    return 0;
}

int64_t xum_nle_flush_src(void *handle) {
    XumNlePipe *n = (XumNlePipe *)handle;
    if (!n) return -1;
    if (n->src_dec) VTDecompressionSessionWaitForAsynchronousFrames(n->src_dec);
    pthread_mutex_lock(&n->dec_lock);
    n->src_flushed = 1;
    pthread_cond_broadcast(&n->dec_cond);
    pthread_mutex_unlock(&n->dec_lock);
    return 0;
}

// Pops next PTS-ordered NV12 IOSurface into n->curr_pb. Returns 1 on frame, 0 on clean EOF.
int64_t xum_nle_pop_src(void *handle) {
    XumNlePipe *n = (XumNlePipe *)handle;
    if (!n) return 0;
    CVPixelBufferRef pb = NULL;
    pthread_mutex_lock(&n->dec_lock);
    while (1) {
        if (n->q_len > n->reorder_depth || (n->src_flushed && n->q_len > 0)) {
            int best = 0;
            for (int i = 1; i < n->q_len; i++) if (n->q[i].pts < n->q[best].pts) best = i;
            pb = n->q[best].pb;
            for (int i = best; i + 1 < n->q_len; i++) n->q[i] = n->q[i + 1];
            n->q_len--;
            int sig_sem = 0;
            if (!n->burst_mode) {
                if (n->inflight_held > 0) n->inflight_held--;
                sig_sem = 1;
            }
            pthread_mutex_unlock(&n->dec_lock);
            if (sig_sem) dispatch_semaphore_signal(n->dec_sem);
            break;
        }
        if (n->src_flushed && n->q_len == 0) {
            pthread_mutex_unlock(&n->dec_lock);
            return 0;
        }
        pthread_cond_wait(&n->dec_cond, &n->dec_lock);
    }
    if (n->curr_pb) CVPixelBufferRelease(n->curr_pb);
    n->curr_pb = pb;
    return 1;
}

// Flush current GOP, sort its NV12 IOSurfaces by PTS, emit forward or reverse 100% zero-copy,
// and immediately release all GOP buffers! Returns number of frames emitted.
int64_t xum_nle_emit_gop(void *handle, int64_t reverse_flag, int64_t skip_first,
                         int64_t start_pts, int64_t dur_tick) {
    XumNlePipe *n = (XumNlePipe *)handle;
    if (!n) return -1;
    xum_nle_flush_src(n);

    pthread_mutex_lock(&n->dec_lock);
    int cnt = n->q_len;
    XumNleFrame *arr = NULL;
    if (cnt > 0) {
        arr = (XumNleFrame *)malloc((size_t)cnt * sizeof(XumNleFrame));
        memcpy(arr, n->q, (size_t)cnt * sizeof(XumNleFrame));
        n->q_len = 0;
        while (n->inflight_held > 0) {
            n->inflight_held--;
            dispatch_semaphore_signal(n->dec_sem);
        }
    }
    n->src_flushed = 0;
    pthread_mutex_unlock(&n->dec_lock);
    if (cnt == 0 || !arr) { free(arr); return 0; }

    // Insertion sort by PTS (GOP size typically 15..90 frames -> microseconds)
    for (int i = 1; i < cnt; i++) {
        XumNleFrame key = arr[i];
        int j = i - 1;
        while (j >= 0 && arr[j].pts > key.pts) { arr[j + 1] = arr[j]; j--; }
        arr[j + 1] = key;
    }

    int64_t emitted = 0;
    int64_t pts = start_pts;
    if (reverse_flag) {
        int i = cnt - 1 - (skip_first ? 1 : 0);
        for (; i >= 0; i--) {
            if (nle_submit_comp(n, NULL, n->src_ar, 0, arr[i].pb, n->src_ar, n->src_p010, 0, 0.0f, pts, dur_tick) != 0) break;
            pts += dur_tick;
            emitted++;
        }
    } else {
        int i = skip_first ? 1 : 0;
        for (; i < cnt; i++) {
            if (nle_submit_comp(n, NULL, n->src_ar, 0, arr[i].pb, n->src_ar, n->src_p010, 0, 0.0f, pts, dur_tick) != 0) break;
            pts += dur_tick;
            emitted++;
        }
    }
    for (int i = 0; i < cnt; i++) if (arr[i].pb) CVPixelBufferRelease(arr[i].pb);
    free(arr);
    return emitted;
}

// Multi-clip NLE operations (action: 0=render_curr, 1=render_tail[idx], 2=render_trans(tail[idx], curr),
// 3=stash_curr_to_next_tail, 4=commit_next_tail)
int64_t xum_nle_timeline_op(void *handle, int64_t action, int64_t tail_idx, int64_t trans_mode,
                            double trans_t, int64_t out_pts, int64_t out_dur) {
    XumNlePipe *n = (XumNlePipe *)handle;
    if (!n) return -1;
    if (action == 0) {
        return nle_submit_comp(n, NULL, n->src_ar, 0, n->curr_pb, n->src_ar, n->src_p010, 0, 0.0f, out_pts, out_dur);
    } else if (action == 1) {
        if (tail_idx < 0 || tail_idx >= n->tail_len) return -2;
        return nle_submit_comp(n, NULL, n->tail_ars[tail_idx], 0, n->tail_pbs[tail_idx], n->tail_ars[tail_idx], n->tail_p010[tail_idx], 0, 0.0f, out_pts, out_dur);
    } else if (action == 2) {
        if (tail_idx < 0 || tail_idx >= n->tail_len || !n->curr_pb) return -2;
        return nle_submit_comp(n, n->tail_pbs[tail_idx], n->tail_ars[tail_idx], n->tail_p010[tail_idx],
                               n->curr_pb, n->src_ar, n->src_p010, (uint32_t)trans_mode, (float)trans_t, out_pts, out_dur);
    } else if (action == 3) {
        if (!n->curr_pb) return -3;
        if (n->next_tail_len >= n->next_tail_cap) {
            int ncap = (n->next_tail_cap == 0) ? 32 : (n->next_tail_cap * 2);
            n->next_tail_pbs = (CVPixelBufferRef *)realloc(n->next_tail_pbs, (size_t)ncap * sizeof(CVPixelBufferRef));
            n->next_tail_ars = (float *)realloc(n->next_tail_ars, (size_t)ncap * sizeof(float));
            n->next_tail_p010 = (int *)realloc(n->next_tail_p010, (size_t)ncap * sizeof(int));
            n->next_tail_cap = ncap;
        }
        CVPixelBufferRetain(n->curr_pb);
        n->next_tail_pbs[n->next_tail_len] = n->curr_pb;
        n->next_tail_ars[n->next_tail_len] = n->src_ar;
        n->next_tail_p010[n->next_tail_len] = n->src_p010;
        n->next_tail_len++;
        return 0;
    } else if (action == 4) {
        for (int i = 0; i < n->tail_len; i++) if (n->tail_pbs[i]) CVPixelBufferRelease(n->tail_pbs[i]);
        free(n->tail_pbs); free(n->tail_ars); free(n->tail_p010);
        n->tail_pbs = n->next_tail_pbs; n->tail_ars = n->next_tail_ars; n->tail_p010 = n->next_tail_p010;
        n->tail_len = n->next_tail_len; n->tail_cap = n->next_tail_cap;
        n->next_tail_pbs = NULL; n->next_tail_ars = NULL; n->next_tail_p010 = NULL;
        n->next_tail_len = 0; n->next_tail_cap = 0;
        return 0;
    }
    return -4;
}

int64_t xum_nle_finish(void *handle) {
    XumNlePipe *n = (XumNlePipe *)handle;
    if (!n) return -1;
    @autoreleasepool {
        if (n->in_flight_sem) {
            for (int i = 0; i < 6; i++) dispatch_semaphore_wait(n->in_flight_sem, DISPATCH_TIME_FOREVER);
            for (int i = 0; i < 6; i++) dispatch_semaphore_signal(n->in_flight_sem);
        }
        if (n->enc_serial_q) dispatch_sync(n->enc_serial_q, ^{});
        if (n->enc_session) VTCompressionSessionCompleteFrames(n->enc_session, kCMTimeInvalid);
        if (n->out_fp) { fflush(n->out_fp); fclose(n->out_fp); n->out_fp = NULL; }
        if (n->tex_cache) CVMetalTextureCacheFlush(n->tex_cache, 0);
        return (int64_t)n->last_err;
    }
}

int64_t xum_nle_extra_len(void *handle) {
    XumNlePipe *n = (XumNlePipe *)handle;
    return n ? (int64_t)n->extradata_len : 0;
}

int64_t xum_nle_extra_copy(void *handle, uint8_t *dst, int64_t cap) {
    XumNlePipe *n = (XumNlePipe *)handle;
    if (!n || !dst || !n->extradata || n->extradata_len <= 0 || cap < n->extradata_len) return -1;
    memcpy(dst, n->extradata, (size_t)n->extradata_len);
    return (int64_t)n->extradata_len;
}

int64_t xum_nle_sample_count(void *handle) {
    XumNlePipe *n = (XumNlePipe *)handle;
    return n ? n->sample_count : 0;
}

int64_t xum_nle_sample_field(void *handle, int64_t idx, int64_t field) {
    XumNlePipe *n = (XumNlePipe *)handle;
    if (!n || idx < 0 || idx >= n->sample_count) return 0;
    XumNleSample s = n->samples[idx];
    if (field == 0) return s.offset;
    if (field == 1) return s.size;
    if (field == 2) return s.pts;
    if (field == 3) return s.dts;
    if (field == 4) return s.duration;
    return s.is_key;
}

int64_t xum_nle_stat(void *handle, int64_t key) {
    XumNlePipe *n = (XumNlePipe *)handle;
    if (!n) return 0;
    if (key == 0) return n->frames_rendered;
    if (key == 1) return n->zero_copy_frames;
    return (int64_t)n->last_err;
}

void xum_nle_destroy(void *handle) {
    XumNlePipe *n = (XumNlePipe *)handle;
    if (!n) return;
    @autoreleasepool {
        nle_close_src_locked(n);
        free(n->q); n->q = NULL;
        for (int i = 0; i < n->tail_len; i++) if (n->tail_pbs[i]) CVPixelBufferRelease(n->tail_pbs[i]);
        free(n->tail_pbs); free(n->tail_ars); free(n->tail_p010);
        for (int i = 0; i < n->next_tail_len; i++) if (n->next_tail_pbs[i]) CVPixelBufferRelease(n->next_tail_pbs[i]);
        free(n->next_tail_pbs); free(n->next_tail_ars); free(n->next_tail_p010);
        if (n->enc_session) { VTCompressionSessionInvalidate(n->enc_session); CFRelease(n->enc_session); }
        if (n->dst_pool) CVPixelBufferPoolRelease(n->dst_pool);
        if (n->tex_cache) CFRelease(n->tex_cache);
        if (n->out_fp) fclose(n->out_fp);
        free(n->extradata);
        free(n->samples);
        pthread_cond_destroy(&n->dec_cond);
        pthread_mutex_destroy(&n->dec_lock);
        pthread_mutex_destroy(&n->out_lock);
        n->dec_sem = nil; n->enc_serial_q = nil; n->in_flight_sem = nil;
        n->slate_title = nil; n->slate_client = nil; n->slate_spec = nil;
        n->slate_pop = nil; n->slate_digits = nil;
        n->dummy_y = nil; n->dummy_uv = nil; n->dummy_rgba = nil;
        n->pso_comp = nil; n->pso_slate = nil; n->mtl_queue = nil; n->mtl_device = nil;
        free(n);
    }
}
