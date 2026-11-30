// Native macOS Apple Neural Engine (ANE) SoundAnalysis Bridge for xum:
//   - Zero-copy mono downmix into AVAudioPCMBuffer -> SNAudioStreamAnalyzer
//   - SNClassifySoundRequest (SNClassifierIdentifierVersion1, 300+ sound classes)
//   - Interval merging + TSV output: "label\tstart_sec\tend_sec\tpeak_conf\n"
//
// Compiled into libxum_audio_bridge.dylib with -fobjc-arc.

#import <Foundation/Foundation.h>
#import <AVFoundation/AVFoundation.h>
#import <CoreMedia/CoreMedia.h>
#import <SoundAnalysis/SoundAnalysis.h>

#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "../videotoolbox/xum_vision_abi.h"

@interface XumSoundEventItem : NSObject
@property (nonatomic, copy) NSString *label;
@property (nonatomic, assign) double startSec;
@property (nonatomic, assign) double endSec;
@property (nonatomic, assign) double peakConf;
@end

@implementation XumSoundEventItem
@end

API_AVAILABLE(macos(12.0))
@interface XumSoundResultCollector : NSObject <SNResultsObserving>
@property (nonatomic, assign) double minConf;
@property (nonatomic, assign) double totalDurSec;
@property (nonatomic, strong) NSMutableArray<XumSoundEventItem *> *rawEvents;
@property (nonatomic, assign) BOOL didFail;
@end

@implementation XumSoundResultCollector

- (instancetype)initWithMinConf:(double)minConf totalDurSec:(double)totalDurSec {
    self = [super init];
    if (self) {
        _minConf = minConf;
        _totalDurSec = totalDurSec;
        _rawEvents = [[NSMutableArray alloc] init];
        _didFail = NO;
    }
    return self;
}

static NSString *xum_sanitize_label(NSString *raw) {
    if (!raw || raw.length == 0) {
        return @"";
    }
    static NSCharacterSet *badChars = nil;
    static dispatch_once_t onceToken;
    dispatch_once(&onceToken, ^{
        badChars = [NSCharacterSet characterSetWithCharactersInString:@"\t\r\n"];
    });
    if ([raw rangeOfCharacterFromSet:badChars].location == NSNotFound) {
        return raw;
    }
    NSMutableString *s = [raw mutableCopy];
    [s replaceOccurrencesOfString:@"\t" withString:@"_" options:0 range:NSMakeRange(0, s.length)];
    [s replaceOccurrencesOfString:@"\r" withString:@"" options:0 range:NSMakeRange(0, s.length)];
    [s replaceOccurrencesOfString:@"\n" withString:@"_" options:0 range:NSMakeRange(0, s.length)];
    return s;
}

- (void)request:(id<SNRequest>)request didProduceResult:(id<SNResult>)result {
    if (![result isKindOfClass:[SNClassificationResult class]]) {
        return;
    }
    SNClassificationResult *cr = (SNClassificationResult *)result;
    CMTimeRange tr = cr.timeRange;
    double startSec = CMTimeGetSeconds(tr.start);
    double durSec = CMTimeGetSeconds(tr.duration);
    if (!isfinite(startSec) || startSec < 0.0) {
        startSec = 0.0;
    }
    if (!isfinite(durSec) || durSec < 0.0) {
        durSec = 0.0;
    }
    double endSec = startSec + durSec;
    if (self.totalDurSec > 0.0) {
        if (startSec > self.totalDurSec) {
            startSec = self.totalDurSec;
        }
        if (endSec > self.totalDurSec) {
            endSec = self.totalDurSec;
        }
    }
    if (endSec < startSec) {
        endSec = startSec;
    }

    NSArray<SNClassification *> *classifications = cr.classifications;
    int taken = 0;

    @synchronized (self) {
        for (SNClassification *c in classifications) {
            double conf = c.confidence;
            if (!isfinite(conf) || conf < self.minConf) {
                continue;
            }
            NSString *lbl = xum_sanitize_label(c.identifier);
            if (lbl.length == 0) {
                continue;
            }
            XumSoundEventItem *item = [[XumSoundEventItem alloc] init];
            item.label = lbl;
            item.startSec = startSec;
            item.endSec = endSec;
            item.peakConf = conf;
            [self.rawEvents addObject:item];
            taken += 1;
            if (taken >= 3) {
                break;
            }
        }
    }
}

- (void)request:(id<SNRequest>)request didFailWithError:(NSError *)error {
    @synchronized (self) {
        self.didFail = YES;
    }
}

- (void)requestDidComplete:(id<SNRequest>)request {
    // Synchronous completion marker for SNAudioStreamAnalyzer.
}

@end

int64_t xum_sound_ai_available(void) {
    @autoreleasepool {
        if (@available(macOS 12.0, *)) {
            if ([SNClassifySoundRequest class] != nil) {
                return 1;
            }
        }
        return 0;
    }
}

int64_t xum_sound_ai_classify_f32(const float *pcm, int64_t num_frames,
                                  int64_t sample_rate, int64_t channels,
                                  float min_conf, float window_sec,
                                  char *out_buf, int64_t out_cap) {
    if (out_buf && out_cap > 0) {
        out_buf[0] = '\0';
    }
    if (!pcm || num_frames <= 0 || sample_rate <= 0 || channels <= 0 || !out_buf || out_cap <= 0) {
        return -1;
    }

    if (!isfinite(min_conf) || min_conf <= 0.0f) {
        min_conf = 0.35f;
    } else if (min_conf > 1.0f) {
        min_conf = 1.0f;
    }

    if (!isfinite(window_sec) || window_sec <= 0.0f) {
        window_sec = 1.5f;
    } else if (window_sec < 0.5f) {
        window_sec = 0.5f;
    } else if (window_sec > 5.0f) {
        window_sec = 5.0f;
    }

    @autoreleasepool {
        if (@available(macOS 12.0, *)) {
            if ([SNClassifySoundRequest class] == nil) {
                return -2;
            }

            AVAudioFormat *fmt = [[AVAudioFormat alloc] initStandardFormatWithSampleRate:(double)sample_rate
                                                                                channels:1];
            if (!fmt) {
                return -3;
            }

            SNAudioStreamAnalyzer *analyzer = [[SNAudioStreamAnalyzer alloc] initWithFormat:fmt];
            if (!analyzer) {
                return -4;
            }

            NSError *err = nil;
            SNClassifySoundRequest *req =
                [[SNClassifySoundRequest alloc] initWithClassifierIdentifier:SNClassifierIdentifierVersion1
                                                                       error:&err];
            if (!req || err != nil) {
                return -5;
            }

            req.windowDuration = CMTimeMakeWithSeconds((Float64)window_sec, 48000);
            req.overlapFactor = 0.5;

            double totalDurSec = (double)num_frames / (double)sample_rate;
            XumSoundResultCollector *collector =
                [[XumSoundResultCollector alloc] initWithMinConf:(double)min_conf
                                                     totalDurSec:totalDurSec];

            err = nil;
            if (![analyzer addRequest:req withObserver:collector error:&err] || err != nil) {
                return -6;
            }

            const AVAudioFrameCount chunkCap = 16384;
            AVAudioPCMBuffer *buf = [[AVAudioPCMBuffer alloc] initWithPCMFormat:fmt
                                                                  frameCapacity:chunkCap];
            if (!buf || !buf.floatChannelData || !buf.floatChannelData[0]) {
                return -7;
            }

            float *dst = buf.floatChannelData[0];
            int64_t pos = 0;
            const float invCh = 1.0f / (float)channels;

            while (pos < num_frames) {
                int64_t rem = num_frames - pos;
                int64_t n = (rem > (int64_t)chunkCap) ? (int64_t)chunkCap : rem;

                if (channels == 1) {
                    memcpy(dst, pcm + pos, (size_t)n * sizeof(float));
                } else if (channels == 2) {
                    const float *src = pcm + pos * 2;
                    for (int64_t i = 0; i < n; i++) {
                        dst[i] = 0.5f * (src[i * 2] + src[i * 2 + 1]);
                    }
                } else {
                    const float *src = pcm + pos * channels;
                    for (int64_t i = 0; i < n; i++) {
                        const float *frame = src + i * channels;
                        float sum = 0.0f;
                        for (int64_t c = 0; c < channels; c++) {
                            sum += frame[c];
                        }
                        dst[i] = sum * invCh;
                    }
                }

                buf.frameLength = (AVAudioFrameCount)n;
                [analyzer analyzeAudioBuffer:buf atAudioFramePosition:(AVAudioFramePosition)pos];
                pos += n;
            }

            [analyzer completeAnalysis];

            NSArray<XumSoundEventItem *> *rawSnapshot = nil;
            BOOL failed = NO;
            @synchronized (collector) {
                failed = collector.didFail;
                rawSnapshot = [collector.rawEvents copy];
            }

            if (failed && rawSnapshot.count == 0) {
                return -8;
            }
            if (rawSnapshot.count == 0) {
                out_buf[0] = '\0';
                return 0;
            }

            // 1. Sort raw detections by (label ASC, startSec ASC, endSec ASC) to merge identical labels.
            NSArray<XumSoundEventItem *> *byLabel =
                [rawSnapshot sortedArrayUsingComparator:^NSComparisonResult(XumSoundEventItem *a,
                                                                            XumSoundEventItem *b) {
                    NSComparisonResult cmp = [a.label compare:b.label];
                    if (cmp != NSOrderedSame) {
                        return cmp;
                    }
                    if (a.startSec < b.startSec) return NSOrderedAscending;
                    if (a.startSec > b.startSec) return NSOrderedDescending;
                    if (a.endSec < b.endSec) return NSOrderedAscending;
                    if (a.endSec > b.endSec) return NSOrderedDescending;
                    return NSOrderedSame;
                }];

            // 2. Merge adjacent/overlapping intervals with identical label (gap <= window_sec * 0.75).
            const double maxGap = (double)window_sec * 0.75;
            NSMutableArray<XumSoundEventItem *> *merged =
                [NSMutableArray arrayWithCapacity:byLabel.count];

            for (XumSoundEventItem *ev in byLabel) {
                XumSoundEventItem *last = merged.lastObject;
                if (last && [last.label isEqualToString:ev.label] &&
                    ev.startSec <= last.endSec + maxGap) {
                    if (ev.endSec > last.endSec) {
                        last.endSec = ev.endSec;
                    }
                    if (ev.peakConf > last.peakConf) {
                        last.peakConf = ev.peakConf;
                    }
                } else {
                    XumSoundEventItem *copyItem = [[XumSoundEventItem alloc] init];
                    copyItem.label = ev.label;
                    copyItem.startSec = ev.startSec;
                    copyItem.endSec = ev.endSec;
                    copyItem.peakConf = ev.peakConf;
                    [merged addObject:copyItem];
                }
            }

            // 3. Sort merged events by startSec ASC, tie-break by peakConf DESC, then label ASC.
            [merged sortUsingComparator:^NSComparisonResult(XumSoundEventItem *a,
                                                            XumSoundEventItem *b) {
                if (a.startSec < b.startSec) return NSOrderedAscending;
                if (a.startSec > b.startSec) return NSOrderedDescending;
                if (a.peakConf > b.peakConf) return NSOrderedAscending;
                if (a.peakConf < b.peakConf) return NSOrderedDescending;
                return [a.label compare:b.label];
            }];

            // 4. Emit TSV lines "label\t%.3f\t%.3f\t%.4f\n", null-terminated, never overflowing out_cap.
            int64_t written = 0;
            out_buf[0] = '\0';
            char line[512];

            for (XumSoundEventItem *ev in merged) {
                const char *utf8 = [ev.label UTF8String];
                if (!utf8 || utf8[0] == '\0') {
                    continue;
                }
                int n = snprintf(line, sizeof(line), "%s\t%.3f\t%.3f\t%.4f\n",
                                 utf8, ev.startSec, ev.endSec, ev.peakConf);
                if (n <= 0) {
                    continue;
                }
                if ((size_t)n >= sizeof(line)) {
                    n = (int)(sizeof(line) - 1);
                    line[n - 1] = '\n';
                    line[n] = '\0';
                }
                if (written + (int64_t)n + 1 > out_cap) {
                    break;
                }
                memcpy(out_buf + written, line, (size_t)n);
                written += (int64_t)n;
                out_buf[written] = '\0';
            }

            return written;
        }
        return -2;
    }
}
