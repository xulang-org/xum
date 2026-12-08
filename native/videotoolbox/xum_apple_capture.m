#import <AVFoundation/AVFoundation.h>
#import <CoreGraphics/CoreGraphics.h>
#import <CoreMedia/CoreMedia.h>
#import <ScreenCaptureKit/ScreenCaptureKit.h>
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

static void append_line(char *buf, int64_t cap, int64_t *pos, const char *line) {
    if (!buf || !pos || cap <= 0 || !line) return;
    int64_t rem = cap - 1 - *pos;
    if (rem <= 0) return;
    size_t len = strlen(line);
    if ((int64_t)len > rem) len = (size_t)rem;
    memcpy(buf + *pos, line, len);
    *pos += (int64_t)len;
    buf[*pos] = '\0';
}

__attribute__((visibility("default")))
int64_t xum_apple_list_capture_devices(char *buf, int64_t buf_cap) {
    if (!buf || buf_cap <= 1) return -1;
    buf[0] = '\0';
    int64_t pos = 0;

    @autoreleasepool {
        append_line(buf, buf_cap, &pos, "AVFoundation video devices:\n");
        int v_idx = 0;

#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wdeprecated-declarations"
        NSArray<AVCaptureDevice *> *vdevs = [AVCaptureDevice devicesWithMediaType:AVMediaTypeVideo];
        for (AVCaptureDevice *dev in vdevs) {
            char line[512];
            const char *nm = [[dev localizedName] UTF8String];
            snprintf(line, sizeof(line), "[%d] %s\n", v_idx, nm ? nm : "Camera");
            append_line(buf, buf_cap, &pos, line);
            v_idx++;
        }
#pragma clang diagnostic pop

        CGDirectDisplayID displays[16];
        uint32_t disp_count = 0;
        if (CGGetActiveDisplayList(16, displays, &disp_count) == kCGErrorSuccess) {
            for (uint32_t i = 0; i < disp_count; i++) {
                char line[256];
                size_t pw = CGDisplayPixelsWide(displays[i]);
                size_t ph = CGDisplayPixelsHigh(displays[i]);
                snprintf(line, sizeof(line), "[%d] Capture screen %u (%zux%zu)\n",
                         v_idx, (unsigned)i, pw, ph);
                append_line(buf, buf_cap, &pos, line);
                v_idx++;
            }
        }
        if (v_idx == 0) {
            append_line(buf, buf_cap, &pos, "(no video capture devices found)\n");
        }

        append_line(buf, buf_cap, &pos, "AVFoundation audio devices:\n");
        int a_idx = 0;
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wdeprecated-declarations"
        NSArray<AVCaptureDevice *> *adevs = [AVCaptureDevice devicesWithMediaType:AVMediaTypeAudio];
        for (AVCaptureDevice *dev in adevs) {
            char line[512];
            const char *nm = [[dev localizedName] UTF8String];
            snprintf(line, sizeof(line), "[%d] %s\n", a_idx, nm ? nm : "Microphone");
            append_line(buf, buf_cap, &pos, line);
            a_idx++;
        }
#pragma clang diagnostic pop
        if (a_idx == 0) {
            append_line(buf, buf_cap, &pos, "(no audio capture devices found)\n");
        }
    }
    return pos;
}

static CGImageRef capture_display_sck(CGDirectDisplayID target_id,
                                      int64_t crop_x, int64_t crop_y,
                                      int64_t crop_w, int64_t crop_h,
                                      int64_t dst_w, int64_t dst_h,
                                      int *out_perm_denied) {
    if (out_perm_denied) *out_perm_denied = 0;
    if (@available(macOS 14.0, *)) {
        dispatch_queue_t syncQ = dispatch_queue_create("org.xulang.xum.sck.sync", DISPATCH_QUEUE_SERIAL);
        __block SCShareableContent *content = nil;
        __block NSError *content_err = nil;
        __block BOOL timed_out_1 = NO;
        dispatch_semaphore_t sem1 = dispatch_semaphore_create(0);
        [SCShareableContent getShareableContentExcludingDesktopWindows:NO
                                                 onScreenWindowsOnly:YES
                                                   completionHandler:^(SCShareableContent *sc, NSError *err) {
            dispatch_sync(syncQ, ^{
                if (!timed_out_1) {
                    content = sc;
                    content_err = err;
                }
            });
            dispatch_semaphore_signal(sem1);
        }];
        if (dispatch_semaphore_wait(sem1, dispatch_time(DISPATCH_TIME_NOW, 2 * NSEC_PER_SEC)) != 0) {
            dispatch_sync(syncQ, ^{ timed_out_1 = YES; });
            return NULL;
        }
        __block SCShareableContent *got_content = nil;
        __block NSError *got_content_err = nil;
        dispatch_sync(syncQ, ^{
            got_content = content;
            got_content_err = content_err;
        });
        if (got_content_err != nil || got_content == nil || got_content.displays.count == 0) {
            if (out_perm_denied && got_content_err != nil) *out_perm_denied = 1;
            return NULL;
        }

        SCDisplay *picked = got_content.displays.firstObject;
        for (SCDisplay *d in got_content.displays) {
            if (d.displayID == target_id) {
                picked = d;
                break;
            }
        }
        SCContentFilter *filter = [[SCContentFilter alloc] initWithDisplay:picked excludingWindows:@[]];
        SCStreamConfiguration *cfg = [[SCStreamConfiguration alloc] init];
        cfg.width = (size_t)dst_w;
        cfg.height = (size_t)dst_h;
        cfg.showsCursor = YES;
        if (crop_w > 0 && crop_h > 0) {
            cfg.sourceRect = CGRectMake((CGFloat)crop_x, (CGFloat)crop_y, (CGFloat)crop_w, (CGFloat)crop_h);
        }

        __block CGImageRef shot = NULL;
        __block NSError *shot_err = nil;
        __block BOOL timed_out_2 = NO;
        dispatch_semaphore_t sem2 = dispatch_semaphore_create(0);
        [SCScreenshotManager captureImageWithFilter:filter
                                      configuration:cfg
                                  completionHandler:^(CGImageRef image, NSError *err) {
            dispatch_sync(syncQ, ^{
                if (!timed_out_2) {
                    if (image) shot = CGImageRetain(image);
                    shot_err = err;
                }
            });
            dispatch_semaphore_signal(sem2);
        }];
        if (dispatch_semaphore_wait(sem2, dispatch_time(DISPATCH_TIME_NOW, 2 * NSEC_PER_SEC)) != 0) {
            dispatch_sync(syncQ, ^{
                timed_out_2 = YES;
                if (shot) {
                    CGImageRelease(shot);
                    shot = NULL;
                }
            });
            return NULL;
        }
        __block CGImageRef out_shot = NULL;
        __block NSError *got_shot_err = nil;
        dispatch_sync(syncQ, ^{
            out_shot = shot;
            got_shot_err = shot_err;
        });
        if (!out_shot && got_shot_err != nil && out_perm_denied) {
            *out_perm_denied = 1;
        }
        return out_shot;
    }
    return NULL;
}

__attribute__((visibility("default")))
int64_t xum_apple_capture_screen_rgba(int64_t display_idx,
                                      int64_t crop_x, int64_t crop_y,
                                      int64_t crop_w, int64_t crop_h,
                                      uint8_t *out_rgba, int64_t dst_w, int64_t dst_h) {
    if (!out_rgba || dst_w <= 0 || dst_h <= 0) return -1;

    CGDirectDisplayID displays[16];
    uint32_t disp_count = 0;
    if (CGGetActiveDisplayList(16, displays, &disp_count) != kCGErrorSuccess || disp_count == 0) {
        return -1;
    }
    uint32_t idx = 0;
    if (display_idx >= 0 && (uint32_t)display_idx < disp_count) {
        idx = (uint32_t)display_idx;
    }

    int perm_denied = 0;
    CGImageRef src_img = NULL;
    @autoreleasepool {
        src_img = capture_display_sck(displays[idx], crop_x, crop_y, crop_w, crop_h,
                                      dst_w, dst_h, &perm_denied);
        if (!src_img && !perm_denied) {
            typedef CGImageRef (*fn_cg_disp_img)(CGDirectDisplayID);
            fn_cg_disp_img p_disp_img = (fn_cg_disp_img)dlsym(RTLD_DEFAULT, "CGDisplayCreateImage");
            if (p_disp_img) {
                CGImageRef raw_img = p_disp_img(displays[idx]);
                if (raw_img) {
                    if (crop_w > 0 && crop_h > 0) {
                        CGRect rect = CGRectMake((CGFloat)crop_x, (CGFloat)crop_y, (CGFloat)crop_w, (CGFloat)crop_h);
                        CGImageRef cropped = CGImageCreateWithImageInRect(raw_img, rect);
                        if (cropped) {
                            CGImageRelease(raw_img);
                            src_img = cropped;
                        } else {
                            src_img = raw_img;
                        }
                    } else {
                        src_img = raw_img;
                    }
                } else {
                    perm_denied = 1;
                }
            }
        }
    }
    if (!src_img) {
        return perm_denied ? -2 : -1;
    }

    CGColorSpaceRef cs = CGColorSpaceCreateDeviceRGB();
    if (!cs) {
        CGImageRelease(src_img);
        return -1;
    }
    CGContextRef ctx = CGBitmapContextCreate(
        out_rgba,
        (size_t)dst_w,
        (size_t)dst_h,
        8,
        (size_t)dst_w * 4,
        cs,
        (CGBitmapInfo)kCGImageAlphaPremultipliedLast | (CGBitmapInfo)kCGBitmapByteOrder32Big
    );
    CGColorSpaceRelease(cs);
    if (!ctx) {
        CGImageRelease(src_img);
        return -1;
    }

    CGContextSetInterpolationQuality(ctx, kCGInterpolationMedium);
    CGContextDrawImage(ctx, CGRectMake(0, 0, (CGFloat)dst_w, (CGFloat)dst_h), src_img);
    CGContextRelease(ctx);
    CGImageRelease(src_img);
    return 0;
}
