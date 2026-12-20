#ifndef XUM_PLATFORM_H
#define XUM_PLATFORM_H

// Cross-Platform C11 OS Abstraction for macOS, Linux, and Windows native bridges.
// Zero external dependencies; compiles cleanly with Apple Clang, GCC, Clang, MinGW-w64, and MSVC.

#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>

#if defined(_WIN32) || defined(_WIN64)
  #ifndef _WIN32_WINNT
    #define _WIN32_WINNT 0x0600
  #elif _WIN32_WINNT < 0x0600
    #undef _WIN32_WINNT
    #define _WIN32_WINNT 0x0600
  #endif
  #ifndef WIN32_LEAN_AND_MEAN
    #define WIN32_LEAN_AND_MEAN
  #endif
  #include <windows.h>
  #include <process.h>
  #include <stdlib.h>
  #define XUM_OS_WINDOWS 1
  #define XUM_EXPORT __declspec(dllexport)
  #define XUM_INTERNAL

  static inline wchar_t *xum_utf8_to_wide(const char *s) {
      if (!s) return NULL;
      int n = MultiByteToWideChar(CP_UTF8, 0, s, -1, NULL, 0);
      if (n <= 0) return NULL;
      wchar_t *w = (wchar_t *)malloc((size_t)n * sizeof(wchar_t));
      if (!w) return NULL;
      if (MultiByteToWideChar(CP_UTF8, 0, s, -1, w, n) <= 0) {
          free(w);
          return NULL;
      }
      return w;
  }

  static inline FILE *xum_fopen(const char *path, const char *mode) {
      if (!path || !path[0] || !mode || !mode[0]) return NULL;
      wchar_t *wp = xum_utf8_to_wide(path);
      wchar_t *wm = xum_utf8_to_wide(mode);
      FILE *fp = (wp && wm) ? _wfopen(wp, wm) : NULL;
      free(wp);
      free(wm);
      return fp;
  }

  typedef HMODULE xum_dl_t;
  static inline xum_dl_t xum_dl_open(const char *path) {
      if (!path || !path[0]) return NULL;
      wchar_t *wp = xum_utf8_to_wide(path);
      if (wp) {
          HMODULE h = LoadLibraryW(wp);
          free(wp);
          if (h) return h;
      }
      return LoadLibraryA(path);
  }
  static inline void *xum_dl_sym(xum_dl_t h, const char *sym) {
      if (!h || !sym) return NULL;
      return (void *)(uintptr_t)GetProcAddress(h, sym);
  }
  static inline void xum_dl_close(xum_dl_t h) {
      if (h) FreeLibrary(h);
  }

  typedef INIT_ONCE xum_once_t;
  #define XUM_ONCE_INIT INIT_ONCE_STATIC_INIT
  static BOOL CALLBACK xum_once_trampoline(PINIT_ONCE once, PVOID param, PVOID *ctx) {
      (void)once; (void)ctx;
      void (*fn)(void) = (void (*)(void))(uintptr_t)param;
      if (fn) fn();
      return TRUE;
  }
  static inline void xum_call_once(xum_once_t *once, void (*fn)(void)) {
      InitOnceExecuteOnce(once, xum_once_trampoline, (PVOID)(uintptr_t)fn, NULL);
  }

  static inline int xum_cpu_count(void) {
      SYSTEM_INFO si;
      GetSystemInfo(&si);
      return (si.dwNumberOfProcessors > 0) ? (int)si.dwNumberOfProcessors : 1;
  }

  typedef SRWLOCK xum_mutex_t;
  #define XUM_MUTEX_INIT SRWLOCK_INIT
  static inline void xum_mutex_init(xum_mutex_t *m) { InitializeSRWLock(m); }
  static inline void xum_mutex_destroy(xum_mutex_t *m) { (void)m; }
  static inline void xum_mutex_lock(xum_mutex_t *m) { AcquireSRWLockExclusive(m); }
  static inline void xum_mutex_unlock(xum_mutex_t *m) { ReleaseSRWLockExclusive(m); }

  typedef CONDITION_VARIABLE xum_cond_t;
  #define XUM_COND_INIT CONDITION_VARIABLE_INIT
  static inline void xum_cond_init(xum_cond_t *c) { InitializeConditionVariable(c); }
  static inline void xum_cond_destroy(xum_cond_t *c) { (void)c; }
  static inline void xum_cond_wait(xum_cond_t *c, xum_mutex_t *m) {
      SleepConditionVariableSRW(c, m, INFINITE, 0);
  }
  static inline void xum_cond_signal(xum_cond_t *c) { WakeConditionVariable(c); }
  static inline void xum_cond_broadcast(xum_cond_t *c) { WakeAllConditionVariable(c); }

  typedef HANDLE xum_thread_t;
  typedef struct {
      void *(*fn)(void *);
      void *arg;
  } XumWinThreadStart;
  static unsigned __stdcall xum_win_thread_trampoline(void *p) {
      XumWinThreadStart s = *(XumWinThreadStart *)p;
      free(p);
      if (s.fn) (void)s.fn(s.arg);
      return 0;
  }
  static inline int xum_thread_create(xum_thread_t *t, void *(*fn)(void *), void *arg) {
      if (!t || !fn) return -1;
      XumWinThreadStart *s = (XumWinThreadStart *)malloc(sizeof(XumWinThreadStart));
      if (!s) return -1;
      s->fn = fn;
      s->arg = arg;
      uintptr_t h = _beginthreadex(NULL, 0, xum_win_thread_trampoline, s, 0, NULL);
      if (h == 0) {
          free(s);
          return -1;
      }
      *t = (HANDLE)h;
      return 0;
  }
  static inline int xum_thread_join(xum_thread_t t) {
      if (!t) return -1;
      WaitForSingleObject(t, INFINITE);
      CloseHandle(t);
      return 0;
  }

#else
  #include <dlfcn.h>
  #include <pthread.h>
  #include <unistd.h>
  #define XUM_OS_WINDOWS 0
  #define XUM_EXPORT __attribute__((visibility("default")))
  #define XUM_INTERNAL __attribute__((visibility("hidden")))

  static inline FILE *xum_fopen(const char *path, const char *mode) {
      if (!path || !path[0] || !mode || !mode[0]) return NULL;
      return fopen(path, mode);
  }

  typedef void *xum_dl_t;
  static inline xum_dl_t xum_dl_open(const char *path) {
      if (!path || !path[0]) return NULL;
      return dlopen(path, RTLD_NOW | RTLD_LOCAL);
  }
  static inline void *xum_dl_sym(xum_dl_t h, const char *sym) {
      if (!h || !sym) return NULL;
      return dlsym(h, sym);
  }
  static inline void xum_dl_close(xum_dl_t h) {
      if (h) dlclose(h);
  }

  typedef pthread_once_t xum_once_t;
  #define XUM_ONCE_INIT PTHREAD_ONCE_INIT
  static inline void xum_call_once(xum_once_t *once, void (*fn)(void)) {
      pthread_once(once, fn);
  }

  static inline int xum_cpu_count(void) {
      long n = sysconf(_SC_NPROCESSORS_ONLN);
      return (n > 0) ? (int)n : 1;
  }

  typedef pthread_mutex_t xum_mutex_t;
  #define XUM_MUTEX_INIT PTHREAD_MUTEX_INITIALIZER
  static inline void xum_mutex_init(xum_mutex_t *m) { pthread_mutex_init(m, NULL); }
  static inline void xum_mutex_destroy(xum_mutex_t *m) { pthread_mutex_destroy(m); }
  static inline void xum_mutex_lock(xum_mutex_t *m) { pthread_mutex_lock(m); }
  static inline void xum_mutex_unlock(xum_mutex_t *m) { pthread_mutex_unlock(m); }

  typedef pthread_cond_t xum_cond_t;
  #define XUM_COND_INIT PTHREAD_COND_INITIALIZER
  static inline void xum_cond_init(xum_cond_t *c) { pthread_cond_init(c, NULL); }
  static inline void xum_cond_destroy(xum_cond_t *c) { pthread_cond_destroy(c); }
  static inline void xum_cond_wait(xum_cond_t *c, xum_mutex_t *m) { pthread_cond_wait(c, m); }
  static inline void xum_cond_signal(xum_cond_t *c) { pthread_cond_signal(c); }
  static inline void xum_cond_broadcast(xum_cond_t *c) { pthread_cond_broadcast(c); }

  typedef pthread_t xum_thread_t;
  static inline int xum_thread_create(xum_thread_t *t, void *(*fn)(void *), void *arg) {
      if (!t || !fn) return -1;
      return pthread_create(t, NULL, fn, arg) == 0 ? 0 : -1;
  }
  static inline int xum_thread_join(xum_thread_t t) {
      return pthread_join(t, NULL) == 0 ? 0 : -1;
  }
#endif

static inline xum_dl_t xum_dl_open_candidates(const char *const *cands) {
    if (!cands) return NULL;
    for (int i = 0; cands[i] != NULL; i++) {
        xum_dl_t h = xum_dl_open(cands[i]);
        if (h) return h;
    }
    return NULL;
}

// Internal cross-module MT / SIMD helpers shared by xum_portable_media.c & xum_portable_video.c
typedef void (*xum_parallel_fn)(int64_t start, int64_t end, void *ctx);

XUM_INTERNAL void xum_port_parallel_for(int64_t count, int64_t min_chunk, xum_parallel_fn fn, void *ctx);

XUM_INTERNAL void xum_port_plane_crop_scale_u8_mt(const uint8_t *src, int32_t src_w, int32_t src_h, int32_t src_stride,
                                                  int32_t cx, int32_t cy, int32_t cw, int32_t ch,
                                                  uint8_t *dst, int32_t dst_w, int32_t dst_h, int32_t dst_stride);

XUM_INTERNAL void xum_port_yuv420p_to_rgb24_mt(const uint8_t *y_p, int32_t y_stride,
                                               const uint8_t *u_p, int32_t u_stride,
                                               const uint8_t *v_p, int32_t v_stride,
                                               int32_t w, int32_t h, int full_bt601, uint8_t *dst_rgb);

XUM_INTERNAL void xum_port_rgb24_to_yuv420p_mt(const uint8_t *src_rgb, int32_t w, int32_t h,
                                               uint8_t *y_p, int32_t y_stride,
                                               uint8_t *u_p, int32_t u_stride,
                                               uint8_t *v_p, int32_t v_stride);

XUM_INTERNAL void xum_port_rgba32_to_yuv420p_mt(const uint8_t *src_rgba, int32_t w, int32_t h,
                                                uint8_t *y_p, int32_t y_stride,
                                                uint8_t *u_p, int32_t u_stride,
                                                uint8_t *v_p, int32_t v_stride);

// M42 internal cross-TU helpers inside libxum_portable_media
XUM_INTERNAL int64_t xum_port_y8_grade_fx_mt(uint8_t *y_p, int32_t y_stride, int32_t w, int32_t h,
                                             int full_range,
                                             float exposure, float contrast, float gamma,
                                             float sharpen, float vignette,
                                             int64_t posterize_levels, int64_t invert);
XUM_INTERNAL int64_t xum_port_yuv420p_grade_fx_mt(uint8_t *y_p, int32_t y_stride,
                                                  uint8_t *u_p, int32_t u_stride,
                                                  uint8_t *v_p, int32_t v_stride,
                                                  int32_t w, int32_t h,
                                                  int range_flags,
                                                  float exposure, float contrast,
                                                  float saturation, float gamma,
                                                  float sharpen, float vignette,
                                                  int64_t posterize_levels, int64_t invert);
XUM_INTERNAL int xum_av_mjpeg_available(void);
XUM_INTERNAL int64_t xum_av_decode_mjpeg_to_rgb24(const uint8_t *data, int64_t size,
                                                  uint8_t *dst_rgb, int64_t dst_cap,
                                                  int64_t *out_w, int64_t *out_h);

// M43 thread-local MT pool suppression (avoids g_pool contention inside M:N chunk workers)
XUM_INTERNAL void xum_port_set_mt_disabled(int disabled);

#endif
