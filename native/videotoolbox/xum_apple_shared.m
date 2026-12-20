// Shared Apple Media + ANE AI Helpers (`xum_apple_shared.m`):
// Compiled into both `libxum_apple_media.dylib` and `libxum_apple_ai.dylib`
// so non-AI media CLI commands avoid loading Vision.framework / CoreML.framework.

#include "xum_apple_internal.h"
#include <mach/mach_time.h>
#include <sys/stat.h>
#include <unistd.h>

uint64_t now_monotonic_ns(void) {
    static mach_timebase_info_data_t tb = {0, 0};
    static dispatch_once_t once;
    dispatch_once(&once, ^{ mach_timebase_info(&tb); });
    return (mach_absolute_time() * tb.numer) / tb.denom;
}

CMVideoFormatDescriptionRef make_format_desc(int32_t codec, int32_t w, int32_t h,
                                             const uint8_t *extradata, int32_t extradata_len) {
    if (!extradata || extradata_len <= 0) return NULL;
    CMVideoCodecType ct = (codec == XUM_CODEC_HEVC) ? kCMVideoCodecType_HEVC : kCMVideoCodecType_H264;
    NSString *atomKey = (codec == XUM_CODEC_HEVC) ? @"hvcC" : @"avcC";
    NSData *atomData = [NSData dataWithBytes:extradata length:(NSUInteger)extradata_len];
    NSDictionary *atoms = @{ atomKey : atomData };
    NSDictionary *ext = @{
        (__bridge NSString *)kCMFormatDescriptionExtension_SampleDescriptionExtensionAtoms : atoms
    };
    CMVideoFormatDescriptionRef desc = NULL;
    OSStatus st = CMVideoFormatDescriptionCreate(
        kCFAllocatorDefault, ct, w, h, (__bridge CFDictionaryRef)ext, &desc);
    if (st != noErr) return NULL;
    return desc;
}

typedef struct {
    uint64_t hash;
    void *pso_retained;
} XumPsoCacheEntry;

static pthread_mutex_t g_pso_lock = PTHREAD_MUTEX_INITIALIZER;
static XumPsoCacheEntry g_pso_cache[32];
static int g_pso_cache_count = 0;

static uint64_t xum_fnv1a_64(const char *s, int64_t len, const char *tag) {
    uint64_t h = 14695981039346656037ULL;
    for (int64_t i = 0; i < len; i++) {
        h ^= (uint8_t)s[i];
        h *= 1099511628211ULL;
    }
    if (tag) {
        for (const char *p = tag; *p; p++) {
            h ^= (uint8_t)(*p);
            h *= 1099511628211ULL;
        }
    }
    return h;
}

id<MTLComputePipelineState> xum_compile_cached_pso(
    id<MTLDevice> dev, const char *msl_src, int64_t msl_len, const char *fn_name,
    char *err_buf, int64_t err_cap)
{
    uint64_t key = xum_fnv1a_64(msl_src, msl_len, fn_name);
    pthread_mutex_lock(&g_pso_lock);
    for (int i = 0; i < g_pso_cache_count; i++) {
        if (g_pso_cache[i].hash == key && g_pso_cache[i].pso_retained) {
            id<MTLComputePipelineState> hit = (__bridge id<MTLComputePipelineState>)g_pso_cache[i].pso_retained;
            pthread_mutex_unlock(&g_pso_lock);
            return hit;
        }
    }
    pthread_mutex_unlock(&g_pso_lock);

    NSString *srcStr = [[NSString alloc] initWithBytes:msl_src length:(NSUInteger)msl_len encoding:NSUTF8StringEncoding];
    NSError *mtlErr = nil;
    MTLCompileOptions *opts = [MTLCompileOptions new];
    id<MTLLibrary> lib = [dev newLibraryWithSource:srcStr options:opts error:&mtlErr];
    if (!lib) {
        if (err_buf && err_cap > 0) {
            snprintf(err_buf, (size_t)err_cap, "Metal shader compile failed: %s",
                     mtlErr ? [[mtlErr localizedDescription] UTF8String] : "unknown");
        }
        return nil;
    }
    NSString *fnStr = [NSString stringWithUTF8String:fn_name];
    id<MTLFunction> fn = [lib newFunctionWithName:fnStr];
    if (!fn) {
        if (err_buf && err_cap > 0) snprintf(err_buf, (size_t)err_cap, "%s entry point missing", fn_name);
        return nil;
    }

    id<MTLComputePipelineState> pso = nil;
    if (@available(macOS 11.0, *)) {
        NSString *cacheDir = nil;
        NSArray<NSString *> *cachePaths = NSSearchPathForDirectoriesInDomains(NSCachesDirectory, NSUserDomainMask, YES);
        if (cachePaths.count > 0) {
            cacheDir = [[cachePaths[0] stringByAppendingPathComponent:@"org.xulang.xum"] stringByAppendingPathComponent:@"metal"];
        } else {
            cacheDir = [NSTemporaryDirectory() stringByAppendingPathComponent:@"xum-mtl-cache"];
        }
        NSFileManager *fm = [NSFileManager defaultManager];
        NSDictionary *dirAttrs = @{ NSFilePosixPermissions : @(0700) };
        [fm createDirectoryAtPath:cacheDir withIntermediateDirectories:YES attributes:dirAttrs error:nil];

        struct stat st;
        BOOL dir_ok = (lstat([cacheDir fileSystemRepresentation], &st) == 0 && S_ISDIR(st.st_mode) && st.st_uid == getuid());
        if (dir_ok) {
            (void)chmod([cacheDir fileSystemRepresentation], 0700);
            NSString *binName = [NSString stringWithFormat:@"xum_mtl_cache_%016llx.bin", (unsigned long long)key];
            NSString *binPath = [cacheDir stringByAppendingPathComponent:binName];
            NSURL *archURL = [NSURL fileURLWithPath:binPath];
            MTLComputePipelineDescriptor *desc = [MTLComputePipelineDescriptor new];
            desc.computeFunction = fn;

            BOOL hasArch = [fm fileExistsAtPath:binPath];
            if (hasArch) {
                MTLBinaryArchiveDescriptor *ad = [MTLBinaryArchiveDescriptor new];
                ad.url = archURL;
                id<MTLBinaryArchive> arch = [dev newBinaryArchiveWithDescriptor:ad error:nil];
                if (arch) {
                    desc.binaryArchives = @[arch];
                }
            }
            pso = [dev newComputePipelineStateWithDescriptor:desc options:MTLPipelineOptionNone reflection:nil error:&mtlErr];
            if (pso && !hasArch) {
                MTLBinaryArchiveDescriptor *ad = [MTLBinaryArchiveDescriptor new];
                id<MTLBinaryArchive> arch = [dev newBinaryArchiveWithDescriptor:ad error:nil];
                if (arch && [arch addComputePipelineFunctionsWithDescriptor:desc error:nil]) {
                    NSString *tmpPath = [cacheDir stringByAppendingPathComponent:
                                         [NSString stringWithFormat:@"xum_mtl_cache_%016llx.%d.tmp", (unsigned long long)key, (int)getpid()]];
                    NSURL *tmpURL = [NSURL fileURLWithPath:tmpPath];
                    if ([arch serializeToURL:tmpURL error:nil]) {
                        if (rename([tmpPath fileSystemRepresentation], [binPath fileSystemRepresentation]) != 0) {
                            [fm removeItemAtPath:tmpPath error:nil];
                        }
                    }
                    NSArray<NSString *> *items = [fm contentsOfDirectoryAtPath:cacheDir error:nil];
                    NSMutableArray<NSDictionary *> *bins = [NSMutableArray array];
                    for (NSString *nm in items) {
                        if ([nm hasPrefix:@"xum_mtl_cache_"] && [nm hasSuffix:@".bin"]) {
                            NSString *fp = [cacheDir stringByAppendingPathComponent:nm];
                            NSDictionary *at = [fm attributesOfItemAtPath:fp error:nil];
                            NSDate *mt = at[NSFileModificationDate] ?: [NSDate distantPast];
                            [bins addObject:@{@"p": fp, @"t": mt}];
                        }
                    }
                    if (bins.count > 32) {
                        [bins sortUsingComparator:^NSComparisonResult(NSDictionary *a, NSDictionary *b) {
                            return [a[@"t"] compare:b[@"t"]];
                        }];
                        for (NSUInteger di = 0; di < bins.count - 32; di++) {
                            [fm removeItemAtPath:bins[di][@"p"] error:nil];
                        }
                    }
                }
            }
        }
    }
    if (!pso) {
        pso = [dev newComputePipelineStateWithFunction:fn error:&mtlErr];
    }
    if (!pso) {
        if (err_buf && err_cap > 0) snprintf(err_buf, (size_t)err_cap, "Metal compute PSO creation failed");
        return nil;
    }

    pthread_mutex_lock(&g_pso_lock);
    int slot = (g_pso_cache_count < 32) ? g_pso_cache_count++ : (int)(key % 32ULL);
    if (g_pso_cache[slot].pso_retained) {
        CFRelease(g_pso_cache[slot].pso_retained);
    }
    g_pso_cache[slot].hash = key;
    g_pso_cache[slot].pso_retained = (void *)CFBridgingRetain(pso);
    pthread_mutex_unlock(&g_pso_lock);
    return pso;
}

id<MTLDevice> xum_shared_mtl_device(void) {
    static id<MTLDevice> s_dev = nil;
    static dispatch_once_t s_once;
    dispatch_once(&s_once, ^{
        s_dev = MTLCreateSystemDefaultDevice();
    });
    return s_dev;
}
