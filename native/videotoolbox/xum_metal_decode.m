#include "xum_apple_internal.h"
#include <dlfcn.h>
#include <sys/stat.h>

// ============== CoreText Subtitle / Karaoke / Lower-Third Renderer ==============

// Process-wide thread-safe CTFontRef cache so cue transitions never re-resolve fonts/CJK cascades!
CTFontRef xum_cached_ctfont(int bold, CGFloat sz) {
    static pthread_mutex_t flk = PTHREAD_MUTEX_INITIALIZER;
    static struct { int bold; int isz; CTFontRef font; } fcache[32];
    static int fcnt = 0;
    int isz = (int)(sz + 0.5);
    if (isz < 8) isz = 8;
    pthread_mutex_lock(&flk);
    for (int i = 0; i < fcnt; i++) {
        if (fcache[i].bold == bold && fcache[i].isz == isz) {
            CTFontRef f = fcache[i].font;
            CFRetain(f);
            pthread_mutex_unlock(&flk);
            return f;
        }
    }
    pthread_mutex_unlock(&flk);
    CFStringRef name = bold ? CFSTR("HelveticaNeue-Bold") : CFSTR("HelveticaNeue-Medium");
    CTFontRef f = CTFontCreateWithName(name, (CGFloat)isz, NULL);
    if (!f) f = CTFontCreateUIFontForLanguage(kCTFontUIFontSystem, (CGFloat)isz, NULL);
    if (f) {
        pthread_mutex_lock(&flk);
        int dup = 0;
        for (int i = 0; i < fcnt; i++) {
            if (fcache[i].bold == bold && fcache[i].isz == isz) { dup = 1; break; }
        }
        if (!dup && fcnt < 32) {
            CFRetain(f);
            fcache[fcnt].bold = bold;
            fcache[fcnt].isz = isz;
            fcache[fcnt].font = f;
            fcnt++;
        }
        pthread_mutex_unlock(&flk);
    }
    return f;
}

// Render CoreText UTF-8/CJK cue into a premultiplied RGBA8 MTLTexture:
//   - Plain text             : Cinema shadowed subtitle pill
//   - "@@K|theme|pos|idx|w0\tw1..." : Vector CJK/UTF-8 Karaoke caption with glowing active-word pill!
//   - "@@B|theme|pos|title\tsub"    : Broadcast frosted-glass vector CJK/UTF-8 lower-third banner!
id<MTLTexture> render_sub_cue_texture(id<MTLDevice> dev, const char *utf8,
                                      int dst_w, int font_sz, int *out_w, int *out_h,
                                      int *out_anchor) {
    if (out_anchor) *out_anchor = 0; // 0=bottom-center, 1=center, 2=top, 3=bl, 4=br, 5=tl, 6=tr, 7=bottom-full
    if (!dev || !utf8 || !utf8[0]) return nil;
    NSString *full = [NSString stringWithUTF8String:utf8];
    if (!full || full.length == 0) return nil;

    // ---- Mode A: Rich Vector Karaoke Caption ("@@K|theme|pos|active_idx|w0\tw1...") ----
    if ([full hasPrefix:@"@@K|"]) {
        NSArray<NSString *> *parts = [full componentsSeparatedByString:@"|"];
        if (parts.count >= 5) {
            NSString *theme = parts[1];
            NSString *pos = parts[2];
            int active_idx = [parts[3] intValue];
            NSString *joined = [[parts subarrayWithRange:NSMakeRange(4, parts.count - 4)] componentsJoinedByString:@"|"];
            NSArray<NSString *> *words = [joined componentsSeparatedByString:@"\t"];
            if (out_anchor) {
                if ([pos isEqualToString:@"center"]) *out_anchor = 1;
                else if ([pos isEqualToString:@"top"]) *out_anchor = 2;
                else *out_anchor = 0;
            }
            CGFloat fsz = (font_sz > 12) ? (CGFloat)font_sz : (CGFloat)((dst_w >= 3200) ? 92 : (dst_w >= 1800 ? 54 : (dst_w >= 1100 ? 38 : 28)));
            CTFontRef font = xum_cached_ctfont(1, fsz);

            // Theme colors (pill RGB, active text RGB, upcoming RGB, spoken RGB)
            CGFloat pl_r = 0.98, pl_g = 0.80, pl_b = 0.08;
            CGFloat ac_r = 0.04, ac_g = 0.05, ac_b = 0.08;
            CGFloat sp_r = 0.80, sp_g = 0.84, sp_b = 0.90;
            if ([theme isEqualToString:@"cyber"]) {
                pl_r = 0.02; pl_g = 0.71; pl_b = 0.83; ac_r = 0.02; ac_g = 0.05; ac_b = 0.09; sp_r = 0.65; sp_g = 0.95; sp_b = 0.99;
            } else if ([theme isEqualToString:@"cinema"]) {
                pl_r = 0.96; pl_g = 0.62; pl_b = 0.04; ac_r = 0.08; ac_g = 0.05; ac_b = 0.02; sp_r = 0.99; sp_g = 0.90; sp_b = 0.54;
            } else if ([theme isEqualToString:@"minimal"]) {
                pl_r = 0.97; pl_g = 0.98; pl_b = 0.99; ac_r = 0.06; ac_g = 0.09; ac_b = 0.16; sp_r = 0.58; sp_g = 0.64; sp_b = 0.72;
            }

            CGColorSpaceRef cs = CGColorSpaceCreateDeviceRGB();
            CGFloat acC[4] = {ac_r, ac_g, ac_b, 1.0};
            CGFloat inC[4] = {0.98, 0.99, 1.0, 1.0};
            CGFloat spC[4] = {sp_r, sp_g, sp_b, 0.92};
            CGColorRef colAc = CGColorCreate(cs, acC);
            CGColorRef colIn = CGColorCreate(cs, inC);
            CGColorRef colSp = CGColorCreate(cs, spC);

            NSMutableArray *ctWords = [NSMutableArray arrayWithCapacity:words.count];
            CGFloat *wordW = (CGFloat *)calloc(words.count > 0 ? words.count : 1, sizeof(CGFloat));
            CGFloat wordGap = fsz * 0.42;
            CGFloat pillPadX = fsz * 0.28;
            CGFloat pillPadY = fsz * 0.18;
            CGFloat totalW = 0.0;
            for (NSUInteger i = 0; i < words.count; i++) {
                CGColorRef col = ((int)i == active_idx) ? colAc : (((int)i < active_idx) ? colSp : colIn);
                NSDictionary *wa = @{
                    (__bridge NSString *)kCTFontAttributeName : (__bridge id)font,
                    (__bridge NSString *)kCTForegroundColorAttributeName : (__bridge id)col
                };
                NSAttributedString *as = [[NSAttributedString alloc] initWithString:words[i] attributes:wa];
                CTLineRef ctl = CTLineCreateWithAttributedString((__bridge CFAttributedStringRef)as);
                CGFloat asc = 0, desc = 0, lead = 0;
                double lw = CTLineGetTypographicBounds(ctl, &asc, &desc, &lead);
                wordW[i] = (CGFloat)lw;
                totalW += (CGFloat)lw;
                if (i + 1 < words.count) totalW += wordGap;
                [ctWords addObject:(__bridge_transfer id)ctl];
            }

            int padX = (int)(fsz * 0.72);
            int padY = (int)(fsz * 0.46);
            int tw = (int)ceil(totalW) + padX * 2;
            int th = (int)ceil(fsz * 1.45) + padY * 2;
            if (tw > dst_w - 32) tw = dst_w - 32;
            if (tw < 64) tw = 64;
            if (th < 40) th = 40;

            uint8_t *rgba = (uint8_t *)calloc((size_t)tw * (size_t)th * 4, 1);
            CGContextRef ctx = rgba ? CGBitmapContextCreate(rgba, (size_t)tw, (size_t)th, 8, (size_t)tw * 4, cs,
                                                            kCGImageAlphaPremultipliedLast | kCGBitmapByteOrder32Big) : NULL;
            if (ctx) {
                CGContextSetAllowsAntialiasing(ctx, true);
                CGContextSetShouldAntialias(ctx, true);
                CGContextSetAllowsFontSmoothing(ctx, true);

                // Dark frosted rounded backdrop pill
                CGFloat bgR = fsz * 0.38;
                CGPathRef bgP = CGPathCreateWithRoundedRect(CGRectMake(2, 2, tw - 4, th - 4), bgR, bgR, NULL);
                CGContextSetRGBFillColor(ctx, 0.04, 0.06, 0.10, 0.78);
                CGContextAddPath(ctx, bgP);
                CGContextFillPath(ctx);
                CGPathRelease(bgP);

                CGFloat curX = ((CGFloat)tw - totalW) * 0.5;
                if (curX < (CGFloat)padX * 0.5) curX = (CGFloat)padX * 0.5;
                CGFloat baseY = ((CGFloat)th - fsz * 0.78) * 0.5;
                CGContextSetTextMatrix(ctx, CGAffineTransformIdentity);

                for (NSUInteger i = 0; i < ctWords.count; i++) {
                    CTLineRef ctl = (__bridge CTLineRef)ctWords[i];
                    if ((int)i == active_idx) {
                        CGRect pr = CGRectMake(curX - pillPadX, baseY - pillPadY - fsz * 0.14,
                                               wordW[i] + pillPadX * 2.0, fsz * 1.24 + pillPadY * 2.0);
                        CGFloat prRad = fsz * 0.28;
                        CGPathRef pp = CGPathCreateWithRoundedRect(pr, prRad, prRad, NULL);
                        CGContextSetShadowWithColor(ctx, CGSizeMake(0, 0), 0, NULL);
                        CGContextSetRGBFillColor(ctx, pl_r, pl_g, pl_b, 0.97);
                        CGContextAddPath(ctx, pp);
                        CGContextFillPath(ctx);
                        CGPathRelease(pp);
                        CGContextSetTextPosition(ctx, curX, baseY + fsz * 0.04);
                        CTLineDraw(ctl, ctx);
                    } else {
                        CGColorRef shC = CGColorCreateGenericRGB(0, 0, 0, 0.85);
                        CGContextSetShadowWithColor(ctx, CGSizeMake(0, -1.5), 3.0, shC);
                        CGColorRelease(shC);
                        CGContextSetTextPosition(ctx, curX, baseY);
                        CTLineDraw(ctl, ctx);
                    }
                    curX += wordW[i] + wordGap;
                }
                CGContextRelease(ctx);
            }
            free(wordW);
            CGColorRelease(colAc); CGColorRelease(colIn); CGColorRelease(colSp);
            CGColorSpaceRelease(cs); CFRelease(font);

            id<MTLTexture> tex = nil;
            if (rgba) {
                MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm
                                                                                              width:(NSUInteger)tw height:(NSUInteger)th mipmapped:NO];
                td.usage = MTLTextureUsageShaderRead;
                tex = [dev newTextureWithDescriptor:td];
                if (tex) [tex replaceRegion:MTLRegionMake2D(0, 0, (NSUInteger)tw, (NSUInteger)th) mipmapLevel:0 withBytes:rgba bytesPerRow:(NSUInteger)(tw * 4)];
                free(rgba);
            }
            *out_w = tw; *out_h = th;
            return tex;
        }
    }

    // ---- Mode B: Rich Vector Broadcast Lower-Third Banner ("@@B|theme|pos|title\tsubtitle") ----
    if ([full hasPrefix:@"@@B|"]) {
        NSArray<NSString *> *parts = [full componentsSeparatedByString:@"|"];
        if (parts.count >= 4) {
            NSString *theme = parts[1];
            NSString *pos = parts[2];
            NSString *payload = [[parts subarrayWithRange:NSMakeRange(3, parts.count - 3)] componentsJoinedByString:@"|"];
            NSArray<NSString *> *ts = [payload componentsSeparatedByString:@"\t"];
            NSString *title = ts.count > 0 ? ts[0] : @"XUM STUDIO";
            NSString *sub = ts.count > 1 ? ts[1] : @"";
            if (out_anchor) {
                if ([pos isEqualToString:@"br"]) *out_anchor = 4;
                else if ([pos isEqualToString:@"tl"]) *out_anchor = 5;
                else if ([pos isEqualToString:@"tr"]) *out_anchor = 6;
                else if ([pos isEqualToString:@"bottom"]) *out_anchor = 7;
                else *out_anchor = 3; // bl
            }
            CGFloat fszT = (font_sz > 12) ? (CGFloat)font_sz : (CGFloat)((dst_w >= 3200) ? 72 : (dst_w >= 1800 ? 40 : 28));
            CGFloat fszS = fszT * 0.56;
            CTFontRef fontT = xum_cached_ctfont(1, fszT);
            CTFontRef fontS = xum_cached_ctfont(0, fszS);

            CGFloat ar = 0.22, ag = 0.74, ab = 0.97, br = 0.05, bg = 0.08, bb = 0.14;
            if ([theme isEqualToString:@"news"]) { ar = 0.94; ag = 0.27; ab = 0.27; br = 0.06; bg = 0.07; bb = 0.11; }
            else if ([theme isEqualToString:@"gold"]) { ar = 0.98; ag = 0.80; ab = 0.08; br = 0.08; bg = 0.07; bb = 0.06; }
            else if ([theme isEqualToString:@"minimal"]) { ar = 0.97; ag = 0.98; ab = 0.99; br = 0.07; bg = 0.07; bb = 0.08; }
            else if ([theme isEqualToString:@"sunset"]) { ar = 0.98; ag = 0.42; ab = 0.24; br = 0.10; bg = 0.04; bb = 0.14; }
            else if ([theme isEqualToString:@"emerald"]) { ar = 0.06; ag = 0.80; ab = 0.56; br = 0.03; bg = 0.10; bb = 0.09; }
            else if ([theme isEqualToString:@"studio"]) { ar = 0.36; ag = 0.58; ab = 0.98; br = 0.05; bg = 0.07; bb = 0.12; }

            CGColorSpaceRef cs = CGColorSpaceCreateDeviceRGB();
            CGFloat wC[4] = {0.98, 0.99, 1.0, 1.0};
            CGFloat aC[4] = {ar, ag, ab, 1.0};
            CGColorRef colW = CGColorCreate(cs, wC);
            CGColorRef colA = CGColorCreate(cs, aC);

            NSAttributedString *asT = [[NSAttributedString alloc] initWithString:title attributes:@{
                (__bridge NSString *)kCTFontAttributeName : (__bridge id)fontT,
                (__bridge NSString *)kCTForegroundColorAttributeName : (__bridge id)colW
            }];
            CTLineRef ctlT = CTLineCreateWithAttributedString((__bridge CFAttributedStringRef)asT);
            CGFloat asc = 0, desc = 0, lead = 0;
            double wt = CTLineGetTypographicBounds(ctlT, &asc, &desc, &lead);
            CTLineRef ctlS = NULL;
            double ws = 0;
            if (sub.length > 0) {
                NSAttributedString *asS = [[NSAttributedString alloc] initWithString:sub attributes:@{
                    (__bridge NSString *)kCTFontAttributeName : (__bridge id)fontS,
                    (__bridge NSString *)kCTForegroundColorAttributeName : (__bridge id)colA
                }];
                ctlS = CTLineCreateWithAttributedString((__bridge CFAttributedStringRef)asS);
                ws = CTLineGetTypographicBounds(ctlS, &asc, &desc, &lead);
            }

            int accW = (int)(fszT * 0.28);
            if (accW < 6) accW = 6;
            int padL = accW + (int)(fszT * 0.65);
            int padR = (int)(fszT * 0.85);
            int padV = (int)(fszT * 0.42);
            double maxW = (wt > ws) ? wt : ws;
            int tw = (int)ceil(maxW) + padL + padR;
            if ([pos isEqualToString:@"bottom"]) tw = dst_w - 64;
            if (tw > dst_w - 40) tw = dst_w - 40;
            if (tw < 140) tw = 140;
            int th = (int)ceil(fszT * 1.25 + (sub.length > 0 ? (fszS * 1.45) : 0.0)) + padV * 2;
            if (th < 48) th = 48;

            uint8_t *rgba = (uint8_t *)calloc((size_t)tw * (size_t)th * 4, 1);
            CGContextRef ctx = rgba ? CGBitmapContextCreate(rgba, (size_t)tw, (size_t)th, 8, (size_t)tw * 4, cs,
                                                            kCGImageAlphaPremultipliedLast | kCGBitmapByteOrder32Big) : NULL;
            if (ctx) {
                CGContextSetAllowsAntialiasing(ctx, true);
                CGContextSetShouldAntialias(ctx, true);
                CGContextSetAllowsFontSmoothing(ctx, true);

                CGFloat rad = fszT * 0.28;
                CGPathRef cardP = CGPathCreateWithRoundedRect(CGRectMake(1, 1, tw - 2, th - 2), rad, rad, NULL);
                CGContextSaveGState(ctx);
                CGContextAddPath(ctx, cardP);
                CGContextClip(ctx);
                CGContextSetRGBFillColor(ctx, br, bg, bb, 0.86);
                CGContextFillRect(ctx, CGRectMake(0, 0, tw, th));
                // Vibrant left accent stripe
                CGContextSetRGBFillColor(ctx, ar, ag, ab, 0.98);
                CGContextFillRect(ctx, CGRectMake(0, 0, accW, th));
                CGContextRestoreGState(ctx);
                // Crisp subtle border
                CGContextSetRGBStrokeColor(ctx, ar, ag, ab, 0.35);
                CGContextSetLineWidth(ctx, 1.5);
                CGContextAddPath(ctx, cardP);
                CGContextStrokePath(ctx);
                CGPathRelease(cardP);

                CGContextSetTextMatrix(ctx, CGAffineTransformIdentity);
                if (ctlS) {
                    CGContextSetTextPosition(ctx, (CGFloat)padL, (CGFloat)th - (CGFloat)padV - fszT * 0.92);
                    CTLineDraw(ctlT, ctx);
                    CGContextSetTextPosition(ctx, (CGFloat)padL, (CGFloat)padV + fszS * 0.16);
                    CTLineDraw(ctlS, ctx);
                } else {
                    CGContextSetTextPosition(ctx, (CGFloat)padL, ((CGFloat)th - fszT * 0.72) * 0.5);
                    CTLineDraw(ctlT, ctx);
                }
                CGContextRelease(ctx);
            }
            CFRelease(ctlT);
            if (ctlS) CFRelease(ctlS);
            CGColorRelease(colW); CGColorRelease(colA); CGColorSpaceRelease(cs);
            CFRelease(fontT); CFRelease(fontS);

            id<MTLTexture> tex = nil;
            if (rgba) {
                MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm
                                                                                              width:(NSUInteger)tw height:(NSUInteger)th mipmapped:NO];
                td.usage = MTLTextureUsageShaderRead;
                tex = [dev newTextureWithDescriptor:td];
                if (tex) [tex replaceRegion:MTLRegionMake2D(0, 0, (NSUInteger)tw, (NSUInteger)th) mipmapLevel:0 withBytes:rgba bytesPerRow:(NSUInteger)(tw * 4)];
                free(rgba);
            }
            *out_w = tw; *out_h = th;
            return tex;
        }
    }

    // ---- Mode C: Standard Plain Cinema Subtitle Pill (100% backward-compatible!) ----
    NSArray<NSString *> *lines = [full componentsSeparatedByString:@"\n"];

    CGFloat fsz = (font_sz > 10) ? (CGFloat)font_sz : (CGFloat)((dst_w >= 1900) ? 46 : (dst_w >= 1200 ? 32 : 24));
    CTFontRef font = xum_cached_ctfont(1, fsz);

    CGColorSpaceRef cs = CGColorSpaceCreateDeviceRGB();
    CGFloat whiteComp[4] = {1.0, 1.0, 1.0, 1.0};
    CGColorRef white = CGColorCreate(cs, whiteComp);
    NSDictionary *attrs = @{
        (__bridge NSString *)kCTFontAttributeName : (__bridge id)font,
        (__bridge NSString *)kCTForegroundColorAttributeName : (__bridge id)white
    };

    NSMutableArray *ctLines = [NSMutableArray arrayWithCapacity:lines.count];
    CGFloat maxW = 0.0;
    CGFloat lineH = ceil(fsz * 1.32);
    for (NSString *ln in lines) {
        NSAttributedString *as = [[NSAttributedString alloc] initWithString:ln attributes:attrs];
        CTLineRef ctl = CTLineCreateWithAttributedString((__bridge CFAttributedStringRef)as);
        CGFloat asc = 0, desc = 0, lead = 0;
        double lw = CTLineGetTypographicBounds(ctl, &asc, &desc, &lead);
        if (lw > maxW) maxW = (CGFloat)lw;
        [ctLines addObject:(__bridge_transfer id)ctl];
    }

    int padX = (int)(fsz * 0.65);
    int padY = (int)(fsz * 0.35);
    int tw = (int)ceil(maxW) + padX * 2;
    int th = (int)ceil(lineH * (CGFloat)lines.count) + padY * 2;
    if (tw > dst_w - 32) tw = dst_w - 32;
    if (tw < 32) tw = 32;
    if (th < 24) th = 24;

    uint8_t *rgba = (uint8_t *)calloc((size_t)tw * (size_t)th * 4, 1);
    if (!rgba) {
        CGColorRelease(white);
        CGColorSpaceRelease(cs);
        CFRelease(font);
        return nil;
    }

    CGContextRef ctx = CGBitmapContextCreate(rgba, (size_t)tw, (size_t)th, 8, (size_t)tw * 4, cs,
                                             kCGImageAlphaPremultipliedLast | kCGBitmapByteOrder32Big);
    if (ctx) {
        CGContextSetAllowsAntialiasing(ctx, true);
        CGContextSetShouldAntialias(ctx, true);
        CGContextSetAllowsFontSmoothing(ctx, true);

        CGFloat radius = fsz * 0.30;
        CGRect rect = CGRectMake(1, 1, tw - 2, th - 2);
        CGPathRef pill = CGPathCreateWithRoundedRect(rect, radius, radius, NULL);
        CGContextSetRGBFillColor(ctx, 0.04, 0.06, 0.10, 0.78);
        CGContextAddPath(ctx, pill);
        CGContextFillPath(ctx);
        CGPathRelease(pill);

        CGColorRef shadowCol = CGColorCreateGenericRGB(0, 0, 0, 0.85);
        CGContextSetShadowWithColor(ctx, CGSizeMake(0, -1.5), 3.0, shadowCol);
        CGColorRelease(shadowCol);
        CGContextSetTextMatrix(ctx, CGAffineTransformIdentity);
        for (NSUInteger i = 0; i < ctLines.count; i++) {
            CTLineRef ctl = (__bridge CTLineRef)ctLines[i];
            CGFloat asc = 0, desc = 0, lead = 0;
            double lw = CTLineGetTypographicBounds(ctl, &asc, &desc, &lead);
            CGFloat x = ((CGFloat)tw - (CGFloat)lw) * 0.5;
            if (x < (CGFloat)padX * 0.5) x = (CGFloat)padX * 0.5;
            CGFloat y = (CGFloat)th - (CGFloat)padY - ((CGFloat)i + 1.0) * lineH + (lineH - asc) * 0.45;
            CGContextSetTextPosition(ctx, x, y);
            CTLineDraw(ctl, ctx);
        }
        CGContextRelease(ctx);
    }

    CGColorRelease(white);
    CGColorSpaceRelease(cs);
    CFRelease(font);

    MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm
                                                                                  width:(NSUInteger)tw
                                                                                 height:(NSUInteger)th
                                                                              mipmapped:NO];
    td.usage = MTLTextureUsageShaderRead;
    id<MTLTexture> tex = [dev newTextureWithDescriptor:td];
    if (tex) {
        [tex replaceRegion:MTLRegionMake2D(0, 0, (NSUInteger)tw, (NSUInteger)th)
               mipmapLevel:0 withBytes:rgba bytesPerRow:(NSUInteger)(tw * 4)];
    }
    free(rgba);
    *out_w = tw;
    *out_h = th;
    return tex;
}

// ============== Async Pipelined Hardware Decoder (+ Dynamic dav1d AV1) ==============

typedef struct {
    uint8_t *y_buf;
    int32_t w;
    int32_t h;
    size_t byte_len;
    size_t alloc_cap;
    int64_t pts;
} DecYFrame;

#define QDEC_MAX_INFLIGHT 16

typedef struct {
    void *av1_dec;
    const XumAv1PluginApi *av1_api;
    CMVideoFormatDescriptionRef fmt;
    VTDecompressionSessionRef session;
    DecYFrame *queue;
    int q_len;
    int q_cap;
    // Recycled frame slab pool (eliminates 2MB+ macOS vm_allocate/page-fault churn per frame!)
    uint8_t *free_bufs[32];
    int free_cnt;
    size_t buf_cap;
    int32_t is_rgb24;
    int32_t rgb_w;
    int32_t rgb_h;
    VTPixelTransferSessionRef rgb_xfer;
    CVPixelBufferRef rgb_pb;
    int32_t rgb_pb_w;
    int32_t rgb_pb_h;
    OSType rgb_pb_fmt;
    int reorder_depth;
    int flushed;
    int in_flight_vt;
    int has_min_pts;
    int64_t min_pts;
    int32_t last_err;
    pthread_mutex_t lock;
    pthread_cond_t cond;
} XumAppleDecoder;

static void qdec_release_slot(XumAppleDecoder *d) {
    pthread_mutex_lock(&d->lock);
    if (d->in_flight_vt > 0) d->in_flight_vt--;
    pthread_mutex_unlock(&d->lock);
}

static inline void qdec_ycbcr_to_rgb_px(int yi, int cbi, int cri, uint8_t *out, int px_stride) {
    int c = yi - 16; if (c < 0) c = 0;
    int d_cb = cbi - 128;
    int e_cr = cri - 128;
    int rv = (298 * c + 459 * e_cr + 128) >> 8;
    int gv = (298 * c - 55 * d_cb - 136 * e_cr + 128) >> 8;
    int bv = (298 * c + 541 * d_cb + 128) >> 8;
    out[0] = (uint8_t)(rv < 0 ? 0 : (rv > 255 ? 255 : rv));
    out[1] = (uint8_t)(gv < 0 ? 0 : (gv > 255 ? 255 : gv));
    out[2] = (uint8_t)(bv < 0 ? 0 : (bv > 255 ? 255 : bv));
    if (px_stride == 4) out[3] = 255;
}

static int vt_transfer_pb_to_rgb(VTPixelTransferSessionRef *xfer_slot,
                                   CVPixelBufferRef *pb_slot,
                                   int32_t *pb_w, int32_t *pb_h, OSType *pb_fmt,
                                   CVPixelBufferRef srcPB,
                                   int32_t dw, int32_t dh, int px_stride,
                                   int trim_aspect,
                                   uint8_t *dst_buf) {
    if (!xfer_slot || !pb_slot || !srcPB || !dst_buf || dw <= 0 || dh <= 0) return 0;
    OSType dst_fmt = (px_stride == 4) ? kCVPixelFormatType_32RGBA : kCVPixelFormatType_24RGB;
    if (!*xfer_slot) {
        if (VTPixelTransferSessionCreate(kCFAllocatorDefault, xfer_slot) != noErr || !*xfer_slot) return 0;
        VTSessionSetProperty(*xfer_slot, kVTPixelTransferPropertyKey_ScalingMode,
                             trim_aspect ? kVTScalingMode_Trim : kVTScalingMode_Normal);
    }
    if (!*pb_slot || *pb_w != dw || *pb_h != dh || *pb_fmt != dst_fmt) {
        if (*pb_slot) { CVPixelBufferRelease(*pb_slot); *pb_slot = NULL; }
        if (CVPixelBufferCreate(kCFAllocatorDefault, (size_t)dw, (size_t)dh, dst_fmt, NULL, pb_slot) != kCVReturnSuccess || !*pb_slot) {
            return 0;
        }
        *pb_w = dw; *pb_h = dh; *pb_fmt = dst_fmt;
    }
    if (VTPixelTransferSessionTransferImage(*xfer_slot, srcPB, *pb_slot) != noErr) return 0;
    CVPixelBufferLockBaseAddress(*pb_slot, kCVPixelBufferLock_ReadOnly);
    const uint8_t *src = (const uint8_t *)CVPixelBufferGetBaseAddress(*pb_slot);
    size_t bpr = CVPixelBufferGetBytesPerRow(*pb_slot);
    size_t row_bytes = (size_t)dw * (size_t)px_stride;
    if (src) {
        if (bpr == row_bytes) {
            memcpy(dst_buf, src, row_bytes * (size_t)dh);
        } else {
            for (int32_t y = 0; y < dh; y++) {
                memcpy(dst_buf + (size_t)y * row_bytes, src + (size_t)y * bpr, row_bytes);
            }
        }
    }
    CVPixelBufferUnlockBaseAddress(*pb_slot, kCVPixelBufferLock_ReadOnly);
    return (src != NULL) ? 1 : 0;
}

static void qdec_cb(void *refCon, void *sourceFrameRefCon, OSStatus status,
                    VTDecodeInfoFlags infoFlags, CVImageBufferRef imageBuffer,
                    CMTime pts, CMTime duration) {
    (void)sourceFrameRefCon; (void)infoFlags; (void)duration;
    XumAppleDecoder *d = (XumAppleDecoder *)refCon;
    if (!d) return;
    if (status != noErr || !imageBuffer) {
        if (status != noErr && status != -17694) d->last_err = (int32_t)status;
        qdec_release_slot(d);
        return;
    }
    int64_t pts_v = CMTIME_IS_VALID(pts) ? pts.value : 0;
    if (d->has_min_pts && pts_v < d->min_pts) {
        qdec_release_slot(d);
        return;
    }
    CVPixelBufferRef pb = (CVPixelBufferRef)imageBuffer;
    size_t w = CVPixelBufferGetWidthOfPlane(pb, 0);
    size_t h = CVPixelBufferGetHeightOfPlane(pb, 0);
    size_t need = (d->is_rgb24 == 2) ? ((size_t)d->rgb_w * (size_t)d->rgb_h * 4)
                : (d->is_rgb24 == 1) ? ((size_t)d->rgb_w * (size_t)d->rgb_h * 3)
                : (d->is_rgb24 == 3) ? ((size_t)d->rgb_w * (size_t)d->rgb_h)
                : (w * h);

    pthread_mutex_lock(&d->lock);
    if (need > d->buf_cap) {
        for (int i = 0; i < d->free_cnt; i++) free(d->free_bufs[i]);
        d->free_cnt = 0;
        d->buf_cap = need;
    }
    uint8_t *copy = NULL;
    size_t alloc_sz = 0;
    if (d->free_cnt > 0) {
        copy = d->free_bufs[--d->free_cnt];
        alloc_sz = d->buf_cap;
    }
    pthread_mutex_unlock(&d->lock);

    if (!copy) {
        copy = (uint8_t *)malloc(need);
        alloc_sz = need;
    }

    int fast_rgb_done = 0;
    if (copy && (d->is_rgb24 == 2 || ((d->is_rgb24 == 1) && ((int)w != d->rgb_w || (int)h != d->rgb_h)))) {
        int px_stride = (d->is_rgb24 == 2) ? 4 : 3;
        int trim_aspect = (d->is_rgb24 == 2) ? 1 : 0;
        fast_rgb_done = vt_transfer_pb_to_rgb(&d->rgb_xfer, &d->rgb_pb, &d->rgb_pb_w, &d->rgb_pb_h, &d->rgb_pb_fmt,
                                              pb, d->rgb_w, d->rgb_h, px_stride, trim_aspect, copy);
    }

    if (copy && !fast_rgb_done) {
        CVPixelBufferLockBaseAddress(pb, kCVPixelBufferLock_ReadOnly);
        size_t stride = CVPixelBufferGetBytesPerRowOfPlane(pb, 0);
        const uint8_t *src = (const uint8_t *)CVPixelBufferGetBaseAddressOfPlane(pb, 0);
        if (src) {
            OSType pfmt = CVPixelBufferGetPixelFormatType(pb);
            BOOL is10 = (pfmt == kCVPixelFormatType_420YpCbCr10BiPlanarVideoRange ||
                         pfmt == kCVPixelFormatType_420YpCbCr10BiPlanarFullRange);
            if (d->is_rgb24 == 3) {
                int dw = d->rgb_w, dh = d->rgb_h;
                if (w > 0 && h > 0 && dw > 0 && dh > 0) {
                    enum { QDEC_TINY_STACK = 4096 };
                    uint32_t sx_stack[QDEC_TINY_STACK];
                    uint32_t *sx_tbl = sx_stack;
                    int heap_sx = 0;
                    if (dw > QDEC_TINY_STACK) {
                        sx_tbl = (uint32_t *)malloc((size_t)dw * sizeof(uint32_t));
                        heap_sx = 1;
                    }
                    if (sx_tbl) {
                        for (int dx = 0; dx < dw; dx++) {
                            sx_tbl[dx] = (uint32_t)(((size_t)dx * w) / (size_t)dw);
                        }
                        for (int dy = 0; dy < dh; dy++) {
                            size_t sy = ((size_t)dy * h) / (size_t)dh;
                            const uint8_t *yrow = src + sy * stride;
                            uint8_t *out = copy + (size_t)dy * (size_t)dw;
                            if (is10) {
                                const uint16_t *y16 = (const uint16_t *)yrow;
                                for (int dx = 0; dx < dw; dx++) {
                                    out[dx] = (uint8_t)(y16[sx_tbl[dx]] >> 8);
                                }
                            } else {
                                for (int dx = 0; dx < dw; dx++) {
                                    out[dx] = yrow[sx_tbl[dx]];
                                }
                            }
                        }
                        if (heap_sx) free(sx_tbl);
                    }
                }
            } else if (d->is_rgb24) {
                size_t uv_str = CVPixelBufferGetBytesPerRowOfPlane(pb, 1);
                const uint8_t *uv_p = (const uint8_t *)CVPixelBufferGetBaseAddressOfPlane(pb, 1);
                int dw = d->rgb_w, dh = d->rgb_h;
                int px_stride = (d->is_rgb24 == 2) ? 4 : 3;
                if (uv_p && w > 0 && h > 0 && dw > 0 && dh > 0) {
                    if ((int)w == dw && (int)h == dh) {
                        for (int dy = 0; dy < dh; dy++) {
                            size_t sy = (size_t)dy;
                            size_t cy = sy >> 1;
                            const uint8_t *yrow = src + sy * stride;
                            const uint8_t *uvrow = uv_p + cy * uv_str;
                            uint8_t *out = copy + (size_t)dy * (size_t)dw * (size_t)px_stride;
                            if (is10) {
                                const uint16_t *y16 = (const uint16_t *)yrow;
                                const uint16_t *uv16 = (const uint16_t *)uvrow;
                                for (int dx = 0; dx < dw; dx++) {
                                    size_t cx = (size_t)dx >> 1;
                                    qdec_ycbcr_to_rgb_px((int)(y16[dx] >> 8),
                                                         (int)(uv16[cx * 2] >> 8),
                                                         (int)(uv16[cx * 2 + 1] >> 8),
                                                         out + (size_t)dx * (size_t)px_stride, px_stride);
                                }
                            } else {
                                for (int dx = 0; dx < dw; dx++) {
                                    size_t cx = (size_t)dx >> 1;
                                    qdec_ycbcr_to_rgb_px((int)yrow[dx],
                                                         (int)uvrow[cx * 2],
                                                         (int)uvrow[cx * 2 + 1],
                                                         out + (size_t)dx * (size_t)px_stride, px_stride);
                                }
                            }
                        }
                    } else {
                        enum { QDEC_STACK_W = 4096 };
                        uint32_t sx_stack[QDEC_STACK_W];
                        uint32_t *sx_tbl = sx_stack;
                        int heap_sx = 0;
                        if (dw > QDEC_STACK_W) {
                            sx_tbl = (uint32_t *)malloc((size_t)dw * sizeof(uint32_t));
                            heap_sx = 1;
                        }
                        if (sx_tbl) {
                            for (int dx = 0; dx < dw; dx++) {
                                sx_tbl[dx] = (uint32_t)(((size_t)dx * w) / (size_t)dw);
                            }
                            for (int dy = 0; dy < dh; dy++) {
                                size_t sy = ((size_t)dy * h) / (size_t)dh;
                                size_t cy = sy >> 1;
                                const uint8_t *yrow = src + sy * stride;
                                const uint8_t *uvrow = uv_p + cy * uv_str;
                                uint8_t *out = copy + (size_t)dy * (size_t)dw * (size_t)px_stride;
                                if (is10) {
                                    const uint16_t *y16 = (const uint16_t *)yrow;
                                    const uint16_t *uv16 = (const uint16_t *)uvrow;
                                    for (int dx = 0; dx < dw; dx++) {
                                        size_t sx = (size_t)sx_tbl[dx];
                                        size_t cx = sx >> 1;
                                        qdec_ycbcr_to_rgb_px((int)(y16[sx] >> 8),
                                                             (int)(uv16[cx * 2] >> 8),
                                                             (int)(uv16[cx * 2 + 1] >> 8),
                                                             out + (size_t)dx * (size_t)px_stride, px_stride);
                                    }
                                } else {
                                    for (int dx = 0; dx < dw; dx++) {
                                        size_t sx = (size_t)sx_tbl[dx];
                                        size_t cx = sx >> 1;
                                        qdec_ycbcr_to_rgb_px((int)yrow[sx],
                                                             (int)uvrow[cx * 2],
                                                             (int)uvrow[cx * 2 + 1],
                                                             out + (size_t)dx * (size_t)px_stride, px_stride);
                                    }
                                }
                            }
                            if (heap_sx) free(sx_tbl);
                        }
                    }
                }
            } else if (!is10 && stride == w) {
                memcpy(copy, src, need);
            } else {
                for (size_t row = 0; row < h; row++) {
                    if (is10) {
                        const uint16_t *s16 = (const uint16_t *)(src + row * stride);
                        uint8_t *dst = copy + row * w;
                        for (size_t col = 0; col < w; col++) {
                            dst[col] = (uint8_t)(s16[col] >> 8);
                        }
                    } else {
                        memcpy(copy + row * w, src + row * stride, w);
                    }
                }
            }
        }
        CVPixelBufferUnlockBaseAddress(pb, kCVPixelBufferLock_ReadOnly);
    }
    if (!copy) {
        qdec_release_slot(d);
        return;
    }

    pthread_mutex_lock(&d->lock);
    if (d->in_flight_vt > 0) d->in_flight_vt--;
    if (d->q_len >= d->q_cap) {
        int ncap = (d->q_cap == 0) ? 32 : (d->q_cap * 2);
        DecYFrame *nq = (DecYFrame *)realloc(d->queue, (size_t)ncap * sizeof(DecYFrame));
        if (nq) { d->queue = nq; d->q_cap = ncap; }
    }
    if (d->q_len < d->q_cap) {
        d->queue[d->q_len++] = (DecYFrame){
            .y_buf = copy,
            .w = d->is_rgb24 ? d->rgb_w : (int32_t)w,
            .h = d->is_rgb24 ? d->rgb_h : (int32_t)h,
            .byte_len = need,
            .alloc_cap = alloc_sz,
            .pts = pts_v
        };
        pthread_cond_signal(&d->cond);
    } else {
        free(copy);
    }
    pthread_mutex_unlock(&d->lock);
}

void *xum_dec_create(int64_t codec, int64_t w, int64_t h,
                     const uint8_t *extradata, int64_t extra_len, int64_t has_bframes) {
    if (codec == XUM_CODEC_AV1) {
        const XumAv1PluginApi *av1 = xum_get_av1_api();
        if (!av1 || !av1->loaded) return NULL;
        XumAppleDecoder *d = (XumAppleDecoder *)calloc(1, sizeof(XumAppleDecoder));
        if (!d) return NULL;
        d->av1_api = av1;
        d->av1_dec = av1->dec_create(0);
        if (!d->av1_dec) { free(d); return NULL; }
        return (void *)d;
    }
    @autoreleasepool {
        XumAppleDecoder *d = (XumAppleDecoder *)calloc(1, sizeof(XumAppleDecoder));
        if (!d) return NULL;
        pthread_mutex_init(&d->lock, NULL);
        pthread_cond_init(&d->cond, NULL);
        d->reorder_depth = has_bframes ? 6 : 0;
        d->buf_cap = (size_t)w * (size_t)h;
        d->fmt = make_format_desc((int32_t)codec, (int32_t)w, (int32_t)h, extradata, (int32_t)extra_len);
        if (!d->fmt) {
            pthread_cond_destroy(&d->cond);
            pthread_mutex_destroy(&d->lock);
            free(d);
            return NULL;
        }
        NSDictionary *spec = @{
            (__bridge NSString *)kVTVideoDecoderSpecification_EnableHardwareAcceleratedVideoDecoder : @YES
        };
        NSDictionary *dst = @{
            (__bridge NSString *)kCVPixelBufferPixelFormatTypeKey : @(kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange),
            (__bridge NSString *)kCVPixelBufferIOSurfacePropertiesKey : @{}
        };
        VTDecompressionOutputCallbackRecord cb = { qdec_cb, d };
        OSStatus st = VTDecompressionSessionCreate(
            kCFAllocatorDefault, d->fmt, (__bridge CFDictionaryRef)spec,
            (__bridge CFDictionaryRef)dst, &cb, &d->session);
        if (st != noErr || !d->session) {
            CFRelease(d->fmt);
            pthread_cond_destroy(&d->cond);
            pthread_mutex_destroy(&d->lock);
            free(d);
            return NULL;
        }
        VTSessionSetProperty(d->session, kVTDecompressionPropertyKey_RealTime, kCFBooleanFalse);
        return (void *)d;
    }
}

void *xum_dec_create_rgb24(int64_t codec, int64_t w, int64_t h,
                           const uint8_t *extradata, int64_t extra_len, int64_t has_bframes,
                           int64_t dst_w, int64_t dst_h) {
    if (dst_w <= 0 || dst_h <= 0 || codec == XUM_CODEC_AV1) return NULL;
    XumAppleDecoder *d = (XumAppleDecoder *)xum_dec_create(codec, w, h, extradata, extra_len, has_bframes);
    if (!d) return NULL;
    d->is_rgb24 = 1;
    d->rgb_w = (int32_t)dst_w;
    d->rgb_h = (int32_t)dst_h;
    d->buf_cap = (size_t)dst_w * (size_t)dst_h * 3;
    return (void *)d;
}

void *xum_dec_create_rgba(int64_t codec, int64_t w, int64_t h,
                          const uint8_t *extradata, int64_t extra_len, int64_t has_bframes,
                          int64_t dst_w, int64_t dst_h) {
    if (dst_w <= 0 || dst_h <= 0 || codec == XUM_CODEC_AV1) return NULL;
    XumAppleDecoder *d = (XumAppleDecoder *)xum_dec_create(codec, w, h, extradata, extra_len, has_bframes);
    if (!d) return NULL;
    d->is_rgb24 = 2;
    d->rgb_w = (int32_t)dst_w;
    d->rgb_h = (int32_t)dst_h;
    d->buf_cap = (size_t)dst_w * (size_t)dst_h * 4;
    return (void *)d;
}

void *xum_dec_create_luma_tiny(int64_t codec, int64_t w, int64_t h,
                               const uint8_t *extradata, int64_t extra_len, int64_t has_bframes,
                               int64_t dst_w, int64_t dst_h) {
    if (dst_w <= 0 || dst_h <= 0 || codec == XUM_CODEC_AV1) return NULL;
    XumAppleDecoder *d = (XumAppleDecoder *)xum_dec_create(codec, w, h, extradata, extra_len, has_bframes);
    if (!d) return NULL;
    d->is_rgb24 = 3;
    d->rgb_w = (int32_t)dst_w;
    d->rgb_h = (int32_t)dst_h;
    d->buf_cap = (size_t)dst_w * (size_t)dst_h;
    return (void *)d;
}

int64_t xum_dec_set_min_pts(void *handle, int64_t min_pts) {
    XumAppleDecoder *d = (XumAppleDecoder *)handle;
    if (!d || d->av1_dec) return 0;
    pthread_mutex_lock(&d->lock);
    d->has_min_pts = 1;
    d->min_pts = min_pts;
    pthread_mutex_unlock(&d->lock);
    return 1;
}

int64_t xum_dec_feed(void *handle, const uint8_t *data, int64_t size, int64_t pts, int64_t dts, int64_t dur, int64_t timescale) {
    XumAppleDecoder *d = (XumAppleDecoder *)handle;
    if (!d || !data || size <= 0) return -1;
    if (d->av1_dec) return d->av1_api->dec_feed(d->av1_dec, data, size);
    pthread_mutex_lock(&d->lock);
    if (d->in_flight_vt >= QDEC_MAX_INFLIGHT) {
        pthread_mutex_unlock(&d->lock);
        VTDecompressionSessionWaitForAsynchronousFrames(d->session);
        pthread_mutex_lock(&d->lock);
        d->in_flight_vt = 0;
    }
    d->in_flight_vt++;
    pthread_mutex_unlock(&d->lock);
    @autoreleasepool {
        CMBlockBufferRef bb = NULL;
        OSStatus st = CMBlockBufferCreateWithMemoryBlock(
            kCFAllocatorDefault, (void *)data, (size_t)size, kCFAllocatorNull,
            NULL, 0, (size_t)size, 0, &bb);
        if (st != noErr || !bb) {
            qdec_release_slot(d);
            return -2;
        }
        CMSampleTimingInfo ti = {
            .duration = (dur > 0) ? CMTimeMake(dur, (int32_t)timescale) : kCMTimeInvalid,
            .presentationTimeStamp = CMTimeMake(pts, (int32_t)timescale),
            .decodeTimeStamp = CMTimeMake(dts, (int32_t)timescale)
        };
        size_t ssz = (size_t)size;
        CMSampleBufferRef sb = NULL;
        st = CMSampleBufferCreateReady(kCFAllocatorDefault, bb, d->fmt, 1, 1, &ti, 1, &ssz, &sb);
        CFRelease(bb);
        if (st != noErr || !sb) {
            qdec_release_slot(d);
            return -3;
        }
        VTDecodeInfoFlags flags = 0;
        VTDecodeFrameFlags decFlags = kVTDecodeFrame_EnableAsynchronousDecompression | kVTDecodeFrame_EnableTemporalProcessing;
        st = VTDecompressionSessionDecodeFrame(d->session, sb, decFlags, NULL, &flags);
        CFRelease(sb);
        if (st != noErr) {
            qdec_release_slot(d);
        }
        return (int64_t)st;
    }
}

int64_t xum_dec_flush(void *handle) {
    XumAppleDecoder *d = (XumAppleDecoder *)handle;
    if (!d) return -1;
    if (d->av1_dec) return d->av1_api->dec_flush(d->av1_dec);
    VTDecompressionSessionWaitForAsynchronousFrames(d->session);
    pthread_mutex_lock(&d->lock);
    d->reorder_depth = 0;
    d->flushed = 1;
    pthread_cond_broadcast(&d->cond);
    pthread_mutex_unlock(&d->lock);
    return (int64_t)d->last_err;
}

int64_t xum_dec_ready(void *handle) {
    XumAppleDecoder *d = (XumAppleDecoder *)handle;
    if (!d) return 0;
    if (d->av1_dec) return d->av1_api->dec_ready(d->av1_dec);
    pthread_mutex_lock(&d->lock);
    int64_t r = (d->q_len > d->reorder_depth || (d->flushed && d->q_len > 0)) ? 1 : 0;
    pthread_mutex_unlock(&d->lock);
    return r;
}

// Wait until lowest-PTS decoded 8-bit luma plane is available (or EOS after flush) and copy into dst.
int64_t xum_dec_pop_y(void *handle, uint8_t *dst, int64_t cap) {
    XumAppleDecoder *d = (XumAppleDecoder *)handle;
    if (!d || !dst || cap <= 0) return 0;
    if (d->av1_dec) return d->av1_api->dec_pop_y(d->av1_dec, dst, cap);
    pthread_mutex_lock(&d->lock);
    while (d->q_len <= d->reorder_depth && !d->flushed) {
        pthread_cond_wait(&d->cond, &d->lock);
    }
    if (d->q_len == 0) {
        pthread_mutex_unlock(&d->lock);
        return 0;
    }
    int best = 0;
    for (int i = 1; i < d->q_len; i++) {
        if (d->queue[i].pts < d->queue[best].pts) best = i;
    }
    DecYFrame f = d->queue[best];
    d->queue[best] = d->queue[d->q_len - 1];
    d->q_len--;
    pthread_mutex_unlock(&d->lock);

    int64_t n = (int64_t)f.byte_len;
    if (n <= 0) n = (int64_t)f.w * (int64_t)f.h;
    if (n > cap) n = cap;
    memcpy(dst, f.y_buf, (size_t)n);

    // Recycle Y buffer back to pool (zero vm_deallocate churn!)
    pthread_mutex_lock(&d->lock);
    if (d->free_cnt < 32 && f.alloc_cap == d->buf_cap) {
        d->free_bufs[d->free_cnt++] = f.y_buf;
    } else {
        free(f.y_buf);
    }
    pthread_mutex_unlock(&d->lock);
    return n;
}

void xum_dec_destroy(void *handle) {
    XumAppleDecoder *d = (XumAppleDecoder *)handle;
    if (!d) return;
    if (d->av1_dec) {
        d->av1_api->dec_destroy(d->av1_dec);
        free(d);
        return;
    }
    if (d->session) {
        VTDecompressionSessionWaitForAsynchronousFrames(d->session);
        VTDecompressionSessionInvalidate(d->session);
        CFRelease(d->session);
        d->session = NULL;
    }
    if (d->rgb_xfer) {
        VTPixelTransferSessionInvalidate(d->rgb_xfer);
        CFRelease(d->rgb_xfer);
        d->rgb_xfer = NULL;
    }
    if (d->rgb_pb) {
        CVPixelBufferRelease(d->rgb_pb);
        d->rgb_pb = NULL;
    }
    if (d->fmt) CFRelease(d->fmt);
    for (int i = 0; i < d->q_len; i++) free(d->queue[i].y_buf);
    for (int i = 0; i < d->free_cnt; i++) free(d->free_bufs[i]);
    free(d->queue);
    pthread_cond_destroy(&d->cond);
    pthread_mutex_destroy(&d->lock);
    free(d);
}

// ============== Hardware Keyframe Thumbnail Extractor (xum thumb) ==============

typedef struct {
    int32_t dst_w;
    int32_t dst_h;
    uint8_t *out_rgb;
    int got_frame;
} KeyThumbCtx;

static void keythumb_cb(void *refCon, void *sourceFrameRefCon, OSStatus status,
                        VTDecodeInfoFlags infoFlags, CVImageBufferRef imageBuffer,
                        CMTime pts, CMTime duration) {
    (void)sourceFrameRefCon; (void)infoFlags; (void)pts; (void)duration;
    KeyThumbCtx *k = (KeyThumbCtx *)refCon;
    if (!k || status != noErr || !imageBuffer) return;
    CVPixelBufferRef pb = (CVPixelBufferRef)imageBuffer;
    size_t sw = CVPixelBufferGetWidthOfPlane(pb, 0);
    size_t sh = CVPixelBufferGetHeightOfPlane(pb, 0);

    static pthread_mutex_t s_kx_lk = PTHREAD_MUTEX_INITIALIZER;
    static VTPixelTransferSessionRef s_kx = NULL;
    static CVPixelBufferRef s_kpb = NULL;
    static int32_t s_kw = 0, s_kh = 0;
    static OSType s_kfmt = 0;

    if ((int)sw != k->dst_w || (int)sh != k->dst_h) {
        if (pthread_mutex_trylock(&s_kx_lk) == 0) {
            int ok = vt_transfer_pb_to_rgb(&s_kx, &s_kpb, &s_kw, &s_kh, &s_kfmt,
                                            pb, k->dst_w, k->dst_h, 3, 0, k->out_rgb);
            pthread_mutex_unlock(&s_kx_lk);
            if (ok) {
                k->got_frame = 1;
                return;
            }
        } else {
            VTPixelTransferSessionRef tx = NULL;
            CVPixelBufferRef tpb = NULL;
            int32_t tw = 0, th = 0;
            OSType tfmt = 0;
            int ok = vt_transfer_pb_to_rgb(&tx, &tpb, &tw, &th, &tfmt,
                                            pb, k->dst_w, k->dst_h, 3, 0, k->out_rgb);
            if (tpb) CVPixelBufferRelease(tpb);
            if (tx) { VTPixelTransferSessionInvalidate(tx); CFRelease(tx); }
            if (ok) {
                k->got_frame = 1;
                return;
            }
        }
    }

    CVPixelBufferLockBaseAddress(pb, kCVPixelBufferLock_ReadOnly);
    size_t y_str = CVPixelBufferGetBytesPerRowOfPlane(pb, 0);
    size_t uv_str = CVPixelBufferGetBytesPerRowOfPlane(pb, 1);
    const uint8_t *y_p = (const uint8_t *)CVPixelBufferGetBaseAddressOfPlane(pb, 0);
    const uint8_t *uv_p = (const uint8_t *)CVPixelBufferGetBaseAddressOfPlane(pb, 1);
    OSType pfmt = CVPixelBufferGetPixelFormatType(pb);
    BOOL is10 = (pfmt == kCVPixelFormatType_420YpCbCr10BiPlanarVideoRange ||
                 pfmt == kCVPixelFormatType_420YpCbCr10BiPlanarFullRange);

    if (y_p && uv_p && sw > 0 && sh > 0) {
        int dw = k->dst_w, dh = k->dst_h;
        if ((int)sw == dw && (int)sh == dh) {
            for (int dy = 0; dy < dh; dy++) {
                size_t sy = (size_t)dy;
                size_t cy = sy >> 1;
                const uint8_t *yrow = y_p + sy * y_str;
                const uint8_t *uvrow = uv_p + cy * uv_str;
                uint8_t *out = k->out_rgb + (size_t)dy * (size_t)dw * 3;
                if (is10) {
                    const uint16_t *yr = (const uint16_t *)yrow;
                    const uint16_t *uvr = (const uint16_t *)uvrow;
                    for (int dx = 0; dx < dw; dx++) {
                        size_t cx = (size_t)dx >> 1;
                        qdec_ycbcr_to_rgb_px((int)(yr[dx] >> 8),
                                             (int)(uvr[cx * 2] >> 8),
                                             (int)(uvr[cx * 2 + 1] >> 8),
                                             out + (size_t)dx * 3, 3);
                    }
                } else {
                    for (int dx = 0; dx < dw; dx++) {
                        size_t cx = (size_t)dx >> 1;
                        qdec_ycbcr_to_rgb_px((int)yrow[dx],
                                             (int)uvrow[cx * 2],
                                             (int)uvrow[cx * 2 + 1],
                                             out + (size_t)dx * 3, 3);
                    }
                }
            }
        } else {
            for (int dy = 0; dy < dh; dy++) {
                size_t sy = ((size_t)dy * sh) / (size_t)dh;
                size_t cy = sy >> 1;
                const uint8_t *yrow = y_p + sy * y_str;
                const uint8_t *uvrow = uv_p + cy * uv_str;
                uint8_t *out = k->out_rgb + (size_t)dy * (size_t)dw * 3;
                for (int dx = 0; dx < dw; dx++) {
                    size_t sx = ((size_t)dx * sw) / (size_t)dw;
                    size_t cx = sx >> 1;
                    int yi, cbi, cri;
                    if (is10) {
                        const uint16_t *yr = (const uint16_t *)yrow;
                        const uint16_t *uvr = (const uint16_t *)uvrow;
                        yi  = (int)(yr[sx] >> 8);
                        cbi = (int)(uvr[cx * 2] >> 8);
                        cri = (int)(uvr[cx * 2 + 1] >> 8);
                    } else {
                        yi  = (int)yrow[sx];
                        cbi = (int)uvrow[cx * 2];
                        cri = (int)uvrow[cx * 2 + 1];
                    }
                    qdec_ycbcr_to_rgb_px(yi, cbi, cri, out + (size_t)dx * 3, 3);
                }
            }
        }
        k->got_frame = 1;
    }
    CVPixelBufferUnlockBaseAddress(pb, kCVPixelBufferLock_ReadOnly);
}

int64_t xum_decode_keyframe_rgb24(int64_t codec, int64_t src_w, int64_t src_h,
                                  const uint8_t *extradata, int64_t extra_len,
                                  const uint8_t *pkt, int64_t pkt_len,
                                  int64_t dst_w, int64_t dst_h, uint8_t *out_rgb) {
    if (!pkt || pkt_len <= 0 || !out_rgb || dst_w <= 0 || dst_h <= 0) return -1;
    @autoreleasepool {
        CMVideoFormatDescriptionRef fmt = make_format_desc((int32_t)codec, (int32_t)src_w, (int32_t)src_h,
                                                           extradata, (int32_t)extra_len);
        if (!fmt) return -2;
        KeyThumbCtx ctx = { .dst_w = (int32_t)dst_w, .dst_h = (int32_t)dst_h, .out_rgb = out_rgb, .got_frame = 0 };
        NSDictionary *spec = @{ (__bridge NSString *)kVTVideoDecoderSpecification_EnableHardwareAcceleratedVideoDecoder : @YES };
        NSDictionary *dst = @{
            (__bridge NSString *)kCVPixelBufferPixelFormatTypeKey : @(kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange),
            (__bridge NSString *)kCVPixelBufferIOSurfacePropertiesKey : @{}
        };
        VTDecompressionOutputCallbackRecord cb = { keythumb_cb, &ctx };
        VTDecompressionSessionRef sess = NULL;
        OSStatus st = VTDecompressionSessionCreate(kCFAllocatorDefault, fmt, (__bridge CFDictionaryRef)spec,
                                                   (__bridge CFDictionaryRef)dst, &cb, &sess);
        if (st != noErr || !sess) { CFRelease(fmt); return -3; }

        CMBlockBufferRef bb = NULL;
        st = CMBlockBufferCreateWithMemoryBlock(kCFAllocatorDefault, (void *)pkt, (size_t)pkt_len, kCFAllocatorNull,
                                                NULL, 0, (size_t)pkt_len, 0, &bb);
        if (st == noErr && bb) {
            size_t ssz = (size_t)pkt_len;
            CMSampleBufferRef sb = NULL;
            CMSampleTimingInfo ti = { .duration = kCMTimeInvalid, .presentationTimeStamp = CMTimeMake(0, 60), .decodeTimeStamp = CMTimeMake(0, 60) };
            st = CMSampleBufferCreateReady(kCFAllocatorDefault, bb, fmt, 1, 1, &ti, 1, &ssz, &sb);
            CFRelease(bb);
            if (st == noErr && sb) {
                VTDecodeInfoFlags fl = 0;
                VTDecompressionSessionDecodeFrame(sess, sb, 0, NULL, &fl);
                if (!ctx.got_frame) {
                    VTDecompressionSessionWaitForAsynchronousFrames(sess);
                }
                CFRelease(sb);
            }
        }
        VTDecompressionSessionInvalidate(sess);
        CFRelease(sess);
        CFRelease(fmt);
        return ctx.got_frame ? 0 : -4;
    }
}

// ============== Pure-SDR Fast-Path Detector (shared helpers live in xum_apple_shared.m) ==============

int xum_is_pure_sdr_scale_or_passthrough(const XumPipeConfig *cfg,
                                         const XumFilterUniforms *u,
                                         const char *msl,
                                         int64_t msl_len) {
    if (!cfg || !u || !msl || msl_len <= 0) return 0;
    if (cfg->dst_codec != XUM_CODEC_H264 && cfg->dst_codec != XUM_CODEC_HEVC) return 0;
    if (cfg->src_pix_fmt != XUM_PIX_NV12 || cfg->dst_pix_fmt != XUM_PIX_NV12) return 0;
    if (cfg->pad_cfg != 0) return 0;
    if (cfg->dst_primaries != 1 || cfg->dst_transfer != 1 || cfg->dst_matrix != 1) return 0;
    if (u->src_full_range != u->dst_full_range) return 0;
    if ((uint32_t)cfg->dst_full_range != u->dst_full_range) return 0;
    if (cfg->src_width <= 0 || cfg->src_height <= 0 || cfg->dst_width <= 0 || cfg->dst_height <= 0) return 0;

    if (fabsf(u->crop_x) > 1e-5f || fabsf(u->crop_y) > 1e-5f ||
        fabsf(u->crop_w - 1.0f) > 1e-5f || fabsf(u->crop_h - 1.0f) > 1e-5f) return 0;
    if (fabsf(u->exposure) > 1e-4f || fabsf(u->contrast - 1.0f) > 1e-4f ||
        fabsf(u->saturation - 1.0f) > 1e-4f || fabsf(u->gamma - 1.0f) > 1e-4f) return 0;
    if (u->sharpen > 0.001f || u->vignette > 0.001f || u->blur_radius > 0.01f) return 0;
    if (u->has_overlay != 0 || u->has_lut3d != 0 || u->has_sub != 0 ||
        u->has_audio_reactive != 0 || u->pad_u0 != 0) return 0;

    size_t len = (size_t)msl_len;
    if (!memmem(msl, len, "1.574800f", 9)) return 0;
    if (!memmem(msl, len, "0.212600f", 9)) return 0;
    if (memmem(msl, len, "tex_size", 8) != NULL) return 0;
    if (memmem(msl, len, "TC_FONT", 7) != NULL) return 0;
    if (memmem(msl, len, "eotf_hdr_to_linear", 18) != NULL) return 0;

    static const char *kPureEvalPixel =
        "static inline float3 eval_pixel(uint px, uint py,\n"
        "                                texture2d<float, access::sample> srcY,\n"
        "                                texture2d<float, access::sample> srcUV,\n"
        "                                sampler samp, constant XumUniforms &u) {\n"
        "    float2 norm = (float2(float(px), float(py)) + 0.5f) / float2(float(u.dst_w), float(u.dst_h));\n"
        "    float2 src_uv = float2(u.crop_x + norm.x * u.crop_w, u.crop_y + norm.y * u.crop_h);\n"
        "    float3 rgb = sample_src_rgb(srcY, srcUV, samp, src_uv, u);\n"
        "    return rgb_to_ycbcr(rgb, u.dst_full_range);\n"
        "}\n";
    if (!memmem(msl, len, kPureEvalPixel, strlen(kPureEvalPixel))) return 0;
    return 1;
}

// ============== Lazy ImageIO Single-Frame Saver (avoids loading portable dylib on macOS) ==============

typedef void *(*fn_cgimg_dest_create_url_t)(CFURLRef, CFStringRef, size_t, CFDictionaryRef);
typedef void (*fn_cgimg_dest_add_img_t)(void *, CGImageRef, CFDictionaryRef);
typedef bool (*fn_cgimg_dest_finalize_t)(void *);

int64_t xum_apple_save_rgb24_image(const char *out_path, const uint8_t *rgb,
                                   int64_t w, int64_t h, int64_t is_jpeg, int64_t quality) {
    if (!out_path || !out_path[0] || !rgb || w <= 0 || h <= 0) return -1;

    static dispatch_once_t once;
    static fn_cgimg_dest_create_url_t p_create = NULL;
    static fn_cgimg_dest_add_img_t p_add = NULL;
    static fn_cgimg_dest_finalize_t p_finalize = NULL;
    static CFStringRef kQualityKey = NULL;
    dispatch_once(&once, ^{
        void *h_iio = dlopen("/System/Library/Frameworks/ImageIO.framework/ImageIO", RTLD_LAZY | RTLD_LOCAL);
        if (h_iio) {
            p_create = (fn_cgimg_dest_create_url_t)dlsym(h_iio, "CGImageDestinationCreateWithURL");
            p_add = (fn_cgimg_dest_add_img_t)dlsym(h_iio, "CGImageDestinationAddImage");
            p_finalize = (fn_cgimg_dest_finalize_t)dlsym(h_iio, "CGImageDestinationFinalize");
            CFStringRef *qk = (CFStringRef *)dlsym(h_iio, "kCGImageDestinationLossyCompressionQuality");
            kQualityKey = (qk && *qk) ? *qk : CFSTR("kCGImageDestinationLossyCompressionQuality");
        }
    });
    if (!p_create || !p_add || !p_finalize) return -1;

    size_t row_bytes = (size_t)w * 3;
    size_t total_bytes = row_bytes * (size_t)h;
    CGColorSpaceRef cs = CGColorSpaceCreateDeviceRGB();
    CGDataProviderRef dp = CGDataProviderCreateWithData(NULL, rgb, total_bytes, NULL);
    CGImageRef cgimg = (cs && dp) ? CGImageCreate(
        (size_t)w, (size_t)h, 8, 24, row_bytes, cs,
        kCGBitmapByteOrderDefault | kCGImageAlphaNone, dp, NULL, false, kCGRenderingIntentDefault) : NULL;
    if (!cgimg) {
        if (dp) CGDataProviderRelease(dp);
        if (cs) CGColorSpaceRelease(cs);
        return -1;
    }

    CFStringRef pstr = CFStringCreateWithCString(kCFAllocatorDefault, out_path, kCFStringEncodingUTF8);
    CFURLRef url = pstr ? CFURLCreateWithFileSystemPath(kCFAllocatorDefault, pstr, kCFURLPOSIXPathStyle, false) : NULL;
    if (pstr) CFRelease(pstr);
    if (!url) {
        CGImageRelease(cgimg);
        CGDataProviderRelease(dp);
        CGColorSpaceRelease(cs);
        return -1;
    }

    void *dest = p_create(url, is_jpeg ? CFSTR("public.jpeg") : CFSTR("public.png"), 1, NULL);
    CFRelease(url);
    if (!dest) {
        CGImageRelease(cgimg);
        CGDataProviderRelease(dp);
        CGColorSpaceRelease(cs);
        return -1;
    }

    CFDictionaryRef props = NULL;
    if (is_jpeg && kQualityKey) {
        int64_t q = quality;
        if (q < 1) q = 90;
        if (q > 100) q = 100;
        double qf = (double)q / 100.0;
        CFNumberRef qnum = CFNumberCreate(kCFAllocatorDefault, kCFNumberDoubleType, &qf);
        if (qnum) {
            const void *keys[1] = { kQualityKey };
            const void *vals[1] = { qnum };
            props = CFDictionaryCreate(kCFAllocatorDefault, keys, vals, 1,
                                       &kCFTypeDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks);
            CFRelease(qnum);
        }
    }

    p_add(dest, cgimg, props);
    bool ok = p_finalize(dest);
    if (props) CFRelease(props);
    CFRelease(dest);
    CGImageRelease(cgimg);
    CGDataProviderRelease(dp);
    CGColorSpaceRelease(cs);
    if (!ok) return -1;

    struct stat st;
    if (stat(out_path, &st) == 0 && st.st_size > 0) {
        return (int64_t)st.st_size;
    }
    return 1;
}
