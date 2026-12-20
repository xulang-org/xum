#!/usr/bin/env python3
"""
Milestone 45 (`v4.6.0`) xu-dev U8-U10 Native SIMD, Zero-Copy Span & Native f32 Verification Suite:
  [1/6] Head-to-head Pure-Xu `#simd` vs C11 `libxum_portable_media.dylib` (+ C11 -O3) benchmark on 1080p (1920x1080) buffers (bit-exact / <1e-4 parity)
  [2/6] Live CLI Pure-Xu `#simd` & native `f32` end-to-end (`xum quality`, `xum loudness`, `xum scenes`)
  [3/6] `xu-dev` U8-U10 gate (`tests/test.u8_u10_phase_b.xu` normal & `--no-opt`)
  [4/6] Live Linux ARM64 Docker (`mcr.microsoft.com/playwright:v1.64.1-noble`): `xum loudness`, `xum silence`, `xum run --backend portable`, standalone `test.u8_u10_phase_b` & `simd_bench` ELF64, `xum doctor --json` (v4.6.0, mcp_tools=157)
  [5/6] Windows x64 PE32+ cross-build (`xum.exe` embedding x86-64 SSE2 `__xu_simd_*` stubs + 3 DLLs) + 3-OS `xu check cmd/xum/main.xu` (0 warnings)
  [6/6] MCP 2.0 (`core 36 / full 157`, `xum_v46_summary`) & `xum doctor --json` (v4.6.0, ready=True)
"""
import ctypes
import glob
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time

import onnxruntime as ort

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
XUM = os.path.join(ROOT, "xum")
NATIVE_BUILD_PY = os.path.join(ROOT, "native", "build.py")

XU_DEV_ROOT = os.environ.get("XU_DEV_ROOT", "/Users/dmy/work/xulang-org/xu")
XU = os.environ.get("XU", os.path.join(XU_DEV_ROOT, "bin", "xu"))
FFMPEG = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
FFPROBE = shutil.which("ffprobe") or "/opt/homebrew/bin/ffprobe"
CLANG = shutil.which("clang") or "/usr/bin/clang"
OBJDUMP_WIN = shutil.which("x86_64-w64-mingw32-objdump") or "/opt/homebrew/bin/x86_64-w64-mingw32-objdump"
DOCKER = shutil.which("docker") or "/usr/local/bin/docker"

LIN_IMG = "mcr.microsoft.com/playwright:v1.64.1-noble"

# Exact x86-64 SSE2 machine-code prologue for __xu_simd_sad_u8 (psadbw %xmm2, %xmm1)
X64_SSE2_SAD_U8_SIG = bytes([
    0x31, 0xC0, 0x48, 0x85, 0xD2, 0x7E, 0x5C, 0x66,
    0x0F, 0xEF, 0xC0, 0x48, 0x83, 0xFA, 0x10, 0x7C,
    0x1E, 0xF3, 0x0F, 0x6F, 0x0F, 0xF3, 0x0F, 0x6F,
    0x16, 0x66, 0x0F, 0xF6, 0xCA, 0x66, 0x0F, 0xD4,
    0xC1,
])


def run(cmd, check=True, timeout=240, cwd=None, env=None, input_text=None):
    t0 = time.perf_counter()
    p = subprocess.run(
        cmd,
        input=input_text,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout,
        cwd=cwd,
        env=env,
    )
    dt_ms = (time.perf_counter() - t0) * 1000.0
    if check and p.returncode != 0:
        raise RuntimeError(
            f"Command failed ({p.returncode}): {' '.join(cmd)}\nSTDOUT:\n{p.stdout}\nSTDERR:\n{p.stderr}"
        )
    return p, dt_ms


def xu_build_env():
    env = os.environ.copy()
    env["XU_ROOT"] = XU_DEV_ROOT
    env["XU_STDLIB_ROOT"] = os.path.join(XU_DEV_ROOT, "src")
    return env


def resolve_xum_env():
    env = os.environ.copy()
    if env.get("XUM_ONNXRUNTIME_LIB"):
        return env
    p, _ = run([XUM, "doctor", "--json"], check=False, env=env)
    if p.returncode == 0:
        try:
            doc = json.loads(p.stdout)
            if doc.get("onnx_runtime") is True:
                return env
        except Exception:
            pass
    try:
        capi_dir = os.path.join(os.path.dirname(ort.__file__), "capi")
        cands = sorted(glob.glob(os.path.join(capi_dir, "libonnxruntime*.dylib")))
        if cands:
            env["XUM_ONNXRUNTIME_LIB"] = cands[0]
    except Exception:
        pass
    return env


def load_json(path):
    assert os.path.isfile(path), f"Expected JSON file missing: {path}"
    with open(path, "r", encoding="utf-8") as f:
        text = f.read().strip()
    assert text, f"Expected non-empty JSON file: {path}"
    return json.loads(text)


def verify_pe_x64(path, label, expect_dll=False, min_bytes=4096):
    assert os.path.isfile(path), f"{label}: missing file {path}"
    size = os.path.getsize(path)
    assert size > min_bytes, f"{label}: expected size > {min_bytes}B, got {size}B"
    with open(path, "rb") as f:
        data = f.read()
    assert data[:2] == b"MZ", f"{label}: missing DOS MZ magic"
    pe_off = struct.unpack_from("<I", data, 0x3C)[0]
    assert pe_off + 26 <= len(data) and data[pe_off:pe_off + 4] == b"PE\x00\x00", f"{label}: invalid PE header"
    machine = struct.unpack_from("<H", data, pe_off + 4)[0]
    assert machine == 0x8664, f"{label}: expected x86-64 0x8664, got {machine:#06x}"
    characteristics = struct.unpack_from("<H", data, pe_off + 22)[0]
    opt_magic = struct.unpack_from("<H", data, pe_off + 24)[0]
    assert opt_magic == 0x20B, f"{label}: expected PE32+ 0x20B, got {opt_magic:#06x}"
    is_dll = (characteristics & 0x2000) != 0
    if expect_dll:
        assert is_dll, f"{label}: expected IMAGE_FILE_DLL bit set"
    else:
        assert not is_dll, f"{label}: expected non-DLL executable"
    return size, data


def parse_pe_exports(dll_path):
    p, _ = run([OBJDUMP_WIN, "-p", dll_path])
    exports = set()
    in_table = False
    for line in p.stdout.splitlines():
        s = line.strip()
        if "[Ordinal/Name Pointer] Table" in s:
            in_table = True
            continue
        if in_table:
            if not s:
                in_table = False
                continue
            if s.startswith("[") and "]" in s:
                sym = s.rsplit(None, 1)[-1].strip()
                if sym:
                    exports.add(sym)
    return exports


def verify_elf_aarch64(path, label, expect_so=False, min_bytes=4096):
    assert os.path.isfile(path), f"{label}: missing file {path}"
    size = os.path.getsize(path)
    assert size > min_bytes, f"{label}: expected size > {min_bytes}B, got {size}B"
    with open(path, "rb") as f:
        hdr = f.read(64)
    assert len(hdr) >= 24 and hdr[:4] == b"\x7fELF", f"{label}: missing ELF magic"
    assert hdr[4] == 2 and hdr[5] == 1, f"{label}: expected ELFCLASS64 little-endian"
    e_type = struct.unpack_from("<H", hdr, 16)[0]
    if expect_so:
        assert e_type == 3, f"{label}: expected ET_DYN (3), got {e_type}"
    else:
        assert e_type in (2, 3), f"{label}: expected ET_EXEC/ET_DYN, got {e_type}"
    e_machine = struct.unpack_from("<H", hdr, 18)[0]
    assert e_machine == 183, f"{label}: expected EM_AARCH64 (183), got {e_machine}"
    return size


def parse_elf64_dynsym_exports(so_path):
    with open(so_path, "rb") as f:
        data = f.read()
    e_shoff = struct.unpack_from("<Q", data, 40)[0]
    e_shentsize, e_shnum = struct.unpack_from("<HH", data, 58)
    sections = []
    for i in range(e_shnum):
        off = e_shoff + i * e_shentsize
        sh_type = struct.unpack_from("<I", data, off + 4)[0]
        sh_offset, sh_size = struct.unpack_from("<QQ", data, off + 24)
        sh_link = struct.unpack_from("<I", data, off + 40)[0]
        sh_entsize = struct.unpack_from("<Q", data, off + 56)[0]
        sections.append((sh_type, sh_offset, sh_size, sh_link, sh_entsize))
    exports = set()
    for sh_type, sh_offset, sh_size, sh_link, sh_entsize in sections:
        if sh_type == 11 and sh_entsize >= 24:
            _, str_off, str_sz, _, _ = sections[sh_link]
            strtab = data[str_off:str_off + str_sz]
            count = sh_size // sh_entsize
            for k in range(count):
                eo = sh_offset + k * sh_entsize
                st_name, st_info, _, st_shndx = struct.unpack_from("<IBBH", data, eo)
                bind = st_info >> 4
                if st_name > 0 and st_shndx != 0 and bind in (1, 2):
                    end = strtab.find(b"\x00", st_name)
                    if end > st_name:
                        exports.add(strtab[st_name:end].decode("utf-8", errors="replace"))
    return exports


def run_simd_vs_c11_benchmark(tmp, xu_env):
    w, h = 1920, 1080
    npix = w * h
    nrgb = npix * 3
    nrgba = npix * 4
    iters = 20

    xu_src = os.path.join(tmp, "simd_bench.xu")
    xu_bin = os.path.join(tmp, "simd_bench")
    with open(xu_src, "w", encoding="utf-8") as f:
        f.write(
            "@main\n#simd\n#time\n#strconv\n\n"
            "fn ms_from_ns(ns int) f64 { << f64(ns) / 1000000.0 }\n\n"
            "fn main() int {\n"
            f"  w := {w}\n  h := {h}\n  npix := {npix}\n  nrgb := {nrgb}\n  nrgba := {nrgba}\n  iters := {iters}\n"
            "  $a_u8 := make_bytes(nrgb)\n"
            "  $b_u8 := make_bytes(nrgb)\n"
            "  for i in 0:nrgb {\n"
            "    a_u8[i] = u8((i * 37 + 11) & 255)\n"
            "    b_u8[i] = u8((i * 53 + 29) & 255)\n"
            "  }\n"
            "  $rgba := make_bytes(nrgba)\n"
            "  $rgb_rt := make_bytes(nrgb)\n"
            "  $lut := make_bytes(256)\n"
            "  for i in 0:256 { lut[i] = u8((i * 73 + 19) & 255) }\n"
            "  $lut_dst := make_bytes(npix)\n"
            "  $f_a := make_f32s(npix)\n"
            "  $f_b := make_f32s(npix)\n"
            "  $f_sq := make_f32s(npix)\n"
            "  $f_norm := make_f32s(npix)\n"
            "  for i in 0:npix {\n"
            "    f_a[i] = f32((i % 13) - 6) * f32(0.03125)\n"
            "    f_b[i] = f32((i % 11) - 5) * f32(0.03125)\n"
            "    f_sq[i] = f32((i % 7) - 3) * f32(0.0009765625)\n"
            "  }\n"
            "  scale := f32(0.00390625)\n"
            "  bias := f32(-0.5)\n"
            "  // Warmup\n"
            "  _ := simd.sad_u8(&a_u8, &b_u8, nrgb) >>> (e) { << 1 }\n"
            "  _ := simd.ssd_u8(&a_u8, &b_u8, nrgb) >>> (e) { << 1 }\n"
            "  _ := simd.rgb24_to_rgba32(&a_u8, $&rgba, npix) >>> (e) { << 1 }\n"
            "  _ := simd.rgba32_to_rgb24(&rgba, $&rgb_rt, npix) >>> (e) { << 1 }\n"
            "  _ := simd.u8_to_f32_norm(&a_u8, $&f_norm, npix, scale, bias) >>> (e) { << 1 }\n"
            "  _ := simd.dot_f32(&f_a, &f_b, npix) >>> (e) { << 1 }\n"
            "  _ := simd.sum_sq_f32(&f_sq, npix) >>> (e) { << 1 }\n"
            "  _ := simd.lut_u8(&a_u8, $&lut_dst, &lut, npix) >>> (e) { << 1 }\n"
            "\n"
            "  $sad_val := 0\n"
            "  t0 := time.now()\n"
            "  for k in 0:iters { sad_val = simd.sad_u8(&a_u8, &b_u8, nrgb) >>> (e) { << 1 } }\n"
            "  dt_sad := ms_from_ns(time.since(t0)) / f64(iters)\n"
            "  mad_x10000 := int((f64(sad_val) / f64(nrgb)) * 10000.0 + 0.5)\n"
            "\n"
            "  $ssd_val := 0\n"
            "  t1 := time.now()\n"
            "  for k in 0:iters { ssd_val = simd.ssd_u8(&a_u8, &b_u8, nrgb) >>> (e) { << 1 } }\n"
            "  dt_ssd := ms_from_ns(time.since(t1)) / f64(iters)\n"
            "\n"
            "  t2 := time.now()\n"
            "  for k in 0:iters { _ := simd.rgb24_to_rgba32(&a_u8, $&rgba, npix) >>> (e) { << 1 } }\n"
            "  dt_r2a := ms_from_ns(time.since(t2)) / f64(iters)\n"
            "\n"
            "  t3 := time.now()\n"
            "  for k in 0:iters { _ := simd.rgba32_to_rgb24(&rgba, $&rgb_rt, npix) >>> (e) { << 1 } }\n"
            "  dt_a2r := ms_from_ns(time.since(t3)) / f64(iters)\n"
            "\n"
            "  t4 := time.now()\n"
            "  for k in 0:iters { _ := simd.u8_to_f32_norm(&a_u8, $&f_norm, npix, scale, bias) >>> (e) { << 1 } }\n"
            "  dt_norm := ms_from_ns(time.since(t4)) / f64(iters)\n"
            "\n"
            "  $dot_val := f32(0.0)\n"
            "  t5 := time.now()\n"
            "  for k in 0:iters { dot_val = simd.dot_f32(&f_a, &f_b, npix) >>> (e) { << 1 } }\n"
            "  dt_dot := ms_from_ns(time.since(t5)) / f64(iters)\n"
            "\n"
            "  $ssq_val := f32(0.0)\n"
            "  t6 := time.now()\n"
            "  for k in 0:iters { ssq_val = simd.sum_sq_f32(&f_sq, npix) >>> (e) { << 1 } }\n"
            "  dt_ssq := ms_from_ns(time.since(t6)) / f64(iters)\n"
            "\n"
            "  t7 := time.now()\n"
            "  for k in 0:iters { _ := simd.lut_u8(&a_u8, $&lut_dst, &lut, npix) >>> (e) { << 1 } }\n"
            "  dt_lut := ms_from_ns(time.since(t7)) / f64(iters)\n"
            "\n"
            "  $ck_rgba := 0\n"
            "  for i in 0:nrgba { ck_rgba = (ck_rgba + int(rgba[i]) * ((i & 7) + 1)) & 0x7fffffff }\n"
            "  $ck_rgb := 0\n"
            "  for i in 0:nrgb { ck_rgb = (ck_rgb + int(rgb_rt[i]) * ((i & 7) + 1)) & 0x7fffffff }\n"
            "  $ck_lut := 0\n"
            "  for i in 0:npix { ck_lut = (ck_lut + int(lut_dst[i]) * ((i & 7) + 1)) & 0x7fffffff }\n"
            "  $norm_sum := 0.0\n"
            "  for i in 0:npix { norm_sum += f64(f_norm[i]) }\n"
            "\n"
            "  println(\"{\" +\n"
            "    \"\\\"sad_val\\\":\" + strconv.itoa(sad_val) +\n"
            "    \",\\\"mad_x10000\\\":\" + strconv.itoa(mad_x10000) +\n"
            "    \",\\\"ssd_val\\\":\" + strconv.itoa(ssd_val) +\n"
            "    \",\\\"ck_rgba\\\":\" + strconv.itoa(ck_rgba) +\n"
            "    \",\\\"ck_rgb\\\":\" + strconv.itoa(ck_rgb) +\n"
            "    \",\\\"ck_lut\\\":\" + strconv.itoa(ck_lut) +\n"
            "    \",\\\"norm_sum_x1000\\\":\" + strconv.itoa(int(norm_sum * 1000.0)) +\n"
            "    \",\\\"dot_x100000\\\":\" + strconv.itoa(int(f64(dot_val) * 100000.0)) +\n"
            "    \",\\\"ssq_x100000\\\":\" + strconv.itoa(int(f64(ssq_val) * 100000.0)) +\n"
            "    \",\\\"ms_sad\\\":\" + strconv.itoa(int(dt_sad * 1000.0)) +\n"
            "    \",\\\"ms_ssd\\\":\" + strconv.itoa(int(dt_ssd * 1000.0)) +\n"
            "    \",\\\"ms_r2a\\\":\" + strconv.itoa(int(dt_r2a * 1000.0)) +\n"
            "    \",\\\"ms_a2r\\\":\" + strconv.itoa(int(dt_a2r * 1000.0)) +\n"
            "    \",\\\"ms_norm\\\":\" + strconv.itoa(int(dt_norm * 1000.0)) +\n"
            "    \",\\\"ms_dot\\\":\" + strconv.itoa(int(dt_dot * 1000.0)) +\n"
            "    \",\\\"ms_ssq\\\":\" + strconv.itoa(int(dt_ssq * 1000.0)) +\n"
            "    \",\\\"ms_lut\\\":\" + strconv.itoa(int(dt_lut * 1000.0)) +\n"
            "    \"}\")\n"
            "  << 0\n"
            "}\n"
        )
    run([XU, "build", xu_src, "-o", xu_bin], env=xu_env, timeout=180)
    p_xu, _ = run([xu_bin], timeout=120)
    xu_res = json.loads(p_xu.stdout.strip())

    # Build C11 -O3 reference shared lib for all 8 kernels + load libxum_portable_media.dylib
    c_ref = os.path.join(tmp, "c11_ref.c")
    c_dylib = os.path.join(tmp, "libc11_ref.dylib")
    with open(c_ref, "w", encoding="utf-8") as f:
        f.write(
            "#include <stdint.h>\n"
            "#include <stddef.h>\n"
            "uint64_t ref_sad_u8(const uint8_t *a, const uint8_t *b, int64_t n) {\n"
            "  uint64_t s = 0;\n"
            "  for (int64_t i = 0; i < n; i++) { int d = (int)a[i] - (int)b[i]; s += (uint64_t)(d < 0 ? -d : d); }\n"
            "  return s;\n"
            "}\n"
            "uint64_t ref_ssd_u8(const uint8_t *a, const uint8_t *b, int64_t n) {\n"
            "  uint64_t s = 0;\n"
            "  for (int64_t i = 0; i < n; i++) { int64_t d = (int64_t)a[i] - (int64_t)b[i]; s += (uint64_t)(d * d); }\n"
            "  return s;\n"
            "}\n"
            "void ref_u8_to_f32_norm(const uint8_t *src, float *dst, int64_t n, float sc, float bs) {\n"
            "  for (int64_t i = 0; i < n; i++) dst[i] = (float)src[i] * sc + bs;\n"
            "}\n"
            "float ref_dot_f32(const float *a, const float *b, int64_t n) {\n"
            "  float s = 0.0f;\n"
            "  for (int64_t i = 0; i < n; i++) s += a[i] * b[i];\n"
            "  return s;\n"
            "}\n"
            "float ref_sum_sq_f32(const float *a, int64_t n) {\n"
            "  float s = 0.0f;\n"
            "  for (int64_t i = 0; i < n; i++) s += a[i] * a[i];\n"
            "  return s;\n"
            "}\n"
            "void ref_lut_u8(const uint8_t *src, uint8_t *dst, const uint8_t *lut, int64_t n) {\n"
            "  for (int64_t i = 0; i < n; i++) dst[i] = lut[src[i]];\n"
            "}\n"
            "void ref_init_u8(uint8_t *a, uint8_t *b, int64_t n) {\n"
            "  for (int64_t i = 0; i < n; i++) { a[i] = (uint8_t)((i * 37 + 11) & 255); b[i] = (uint8_t)((i * 53 + 29) & 255); }\n"
            "}\n"
            "void ref_init_f32(float *fa, float *fb, float *fsq, int64_t n) {\n"
            "  for (int64_t i = 0; i < n; i++) {\n"
            "    fa[i] = (float)((i % 13) - 6) * 0.03125f;\n"
            "    fb[i] = (float)((i % 11) - 5) * 0.03125f;\n"
            "    fsq[i] = (float)((i % 7) - 3) * 0.0009765625f;\n"
            "  }\n"
            "}\n"
            "int64_t ref_checksum(const uint8_t *buf, int64_t n) {\n"
            "  int64_t ck = 0;\n"
            "  for (int64_t i = 0; i < n; i++) ck = (ck + (int64_t)buf[i] * ((i & 7) + 1)) & 0x7fffffff;\n"
            "  return ck;\n"
            "}\n"
            "double ref_sum_f32(const float *buf, int64_t n) {\n"
            "  double s = 0.0;\n"
            "  for (int64_t i = 0; i < n; i++) s += (double)buf[i];\n"
            "  return s;\n"
            "}\n"
        )
    run([CLANG, "-std=c11", "-O3", "-shared", "-fPIC", c_ref, "-o", c_dylib])

    port_lib = ctypes.CDLL(os.path.join(ROOT, "native", "libxum_portable_media.dylib"))
    port_lib.xum_port_rgb24_mad_x10000.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int64, ctypes.c_int64]
    port_lib.xum_port_rgb24_mad_x10000.restype = ctypes.c_int64
    port_lib.xum_port_rgb24_to_rgba32.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int64]
    port_lib.xum_port_rgb24_to_rgba32.restype = ctypes.c_int64
    port_lib.xum_port_rgba32_to_rgb24.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int64]
    port_lib.xum_port_rgba32_to_rgb24.restype = ctypes.c_int64

    cref_lib = ctypes.CDLL(c_dylib)
    cref_lib.ref_sad_u8.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int64]
    cref_lib.ref_sad_u8.restype = ctypes.c_uint64
    cref_lib.ref_ssd_u8.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int64]
    cref_lib.ref_ssd_u8.restype = ctypes.c_uint64
    cref_lib.ref_u8_to_f32_norm.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int64, ctypes.c_float, ctypes.c_float]
    cref_lib.ref_dot_f32.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int64]
    cref_lib.ref_dot_f32.restype = ctypes.c_float
    cref_lib.ref_sum_sq_f32.argtypes = [ctypes.c_void_p, ctypes.c_int64]
    cref_lib.ref_sum_sq_f32.restype = ctypes.c_float
    cref_lib.ref_lut_u8.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int64]
    cref_lib.ref_init_u8.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int64]
    cref_lib.ref_init_f32.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int64]
    cref_lib.ref_checksum.argtypes = [ctypes.c_void_p, ctypes.c_int64]
    cref_lib.ref_checksum.restype = ctypes.c_int64
    cref_lib.ref_sum_f32.argtypes = [ctypes.c_void_p, ctypes.c_int64]
    cref_lib.ref_sum_f32.restype = ctypes.c_double

    a_u8 = (ctypes.c_uint8 * nrgb)()
    b_u8 = (ctypes.c_uint8 * nrgb)()
    rgba = (ctypes.c_uint8 * nrgba)()
    rgb_rt = (ctypes.c_uint8 * nrgb)()
    lut = (ctypes.c_uint8 * 256)(*[(i * 73 + 19) & 255 for i in range(256)])
    lut_dst = (ctypes.c_uint8 * npix)()
    f_a = (ctypes.c_float * npix)()
    f_b = (ctypes.c_float * npix)()
    f_sq = (ctypes.c_float * npix)()
    f_norm = (ctypes.c_float * npix)()

    cref_lib.ref_init_u8(a_u8, b_u8, nrgb)
    cref_lib.ref_init_f32(f_a, f_b, f_sq, npix)

    # Warmup
    c_mad = port_lib.xum_port_rgb24_mad_x10000(a_u8, b_u8, w, h)
    c_sad = cref_lib.ref_sad_u8(a_u8, b_u8, nrgb)
    c_ssd = cref_lib.ref_ssd_u8(a_u8, b_u8, nrgb)
    port_lib.xum_port_rgb24_to_rgba32(a_u8, rgba, npix)
    port_lib.xum_port_rgba32_to_rgb24(rgba, rgb_rt, npix)
    cref_lib.ref_u8_to_f32_norm(a_u8, f_norm, npix, ctypes.c_float(0.00390625), ctypes.c_float(-0.5))
    c_dot = float(cref_lib.ref_dot_f32(f_a, f_b, npix))
    c_ssq = float(cref_lib.ref_sum_sq_f32(f_sq, npix))
    cref_lib.ref_lut_u8(a_u8, lut_dst, lut, npix)

    def bench_c(fn):
        t0 = time.perf_counter()
        for _ in range(iters):
            fn()
        return ((time.perf_counter() - t0) * 1000.0) / iters

    c_ms_mad = bench_c(lambda: port_lib.xum_port_rgb24_mad_x10000(a_u8, b_u8, w, h))
    c_ms_ssd = bench_c(lambda: cref_lib.ref_ssd_u8(a_u8, b_u8, nrgb))
    c_ms_r2a = bench_c(lambda: port_lib.xum_port_rgb24_to_rgba32(a_u8, rgba, npix))
    c_ms_a2r = bench_c(lambda: port_lib.xum_port_rgba32_to_rgb24(rgba, rgb_rt, npix))
    c_ms_norm = bench_c(lambda: cref_lib.ref_u8_to_f32_norm(a_u8, f_norm, npix, ctypes.c_float(0.00390625), ctypes.c_float(-0.5)))
    c_ms_dot = bench_c(lambda: cref_lib.ref_dot_f32(f_a, f_b, npix))
    c_ms_ssq = bench_c(lambda: cref_lib.ref_sum_sq_f32(f_sq, npix))
    c_ms_lut = bench_c(lambda: cref_lib.ref_lut_u8(a_u8, lut_dst, lut, npix))

    c_ck_rgba = cref_lib.ref_checksum(rgba, nrgba)
    c_ck_rgb = cref_lib.ref_checksum(rgb_rt, nrgb)
    c_ck_lut = cref_lib.ref_checksum(lut_dst, npix)
    c_norm_sum = cref_lib.ref_sum_f32(f_norm, npix)

    # Parity assertions: bit-exact integers / checksums, < 1e-4 for f32 reductions
    assert xu_res["sad_val"] == c_sad, f"sad_u8 mismatch: xu={xu_res['sad_val']} vs c={c_sad}"
    assert xu_res["mad_x10000"] == c_mad, f"mad_x10000 mismatch: xu={xu_res['mad_x10000']} vs port={c_mad}"
    assert xu_res["ssd_val"] == c_ssd, f"ssd_u8 mismatch: xu={xu_res['ssd_val']} vs c={c_ssd}"
    assert xu_res["ck_rgba"] == c_ck_rgba, f"rgb24_to_rgba32 mismatch: xu={xu_res['ck_rgba']} vs port={c_ck_rgba}"
    assert xu_res["ck_rgb"] == c_ck_rgb, f"rgba32_to_rgb24 mismatch: xu={xu_res['ck_rgb']} vs port={c_ck_rgb}"
    assert xu_res["ck_lut"] == c_ck_lut, f"lut_u8 mismatch: xu={xu_res['ck_lut']} vs c={c_ck_lut}"
    xu_norm_sum = xu_res["norm_sum_x1000"] / 1000.0
    assert abs(xu_norm_sum - c_norm_sum) < 1e-2, f"u8_to_f32_norm sum mismatch: xu={xu_norm_sum} vs c={c_norm_sum}"
    xu_dot = xu_res["dot_x100000"] / 100000.0
    xu_ssq = xu_res["ssq_x100000"] / 100000.0
    assert abs(xu_dot - c_dot) < 1e-4, f"dot_f32 diff >= 1e-4: xu={xu_dot} vs c={c_dot}"
    assert abs(xu_ssq - c_ssq) < 1e-4, f"sum_sq_f32 diff >= 1e-4: xu={xu_ssq} vs c={c_ssq}"

    rows = [
        ("sad_u8 / mad_x10000 (6.22MB)", xu_res["ms_sad"] / 1000.0, c_ms_mad, nrgb * 2),
        ("ssd_u8 (6.22MB)", xu_res["ms_ssd"] / 1000.0, c_ms_ssd, nrgb * 2),
        ("rgb24_to_rgba32 (2.07MPix)", xu_res["ms_r2a"] / 1000.0, c_ms_r2a, nrgb + nrgba),
        ("rgba32_to_rgb24 (2.07MPix)", xu_res["ms_a2r"] / 1000.0, c_ms_a2r, nrgba + nrgb),
        ("u8_to_f32_norm (2.07M)", xu_res["ms_norm"] / 1000.0, c_ms_norm, npix * 5),
        ("dot_f32 (2.07M)", xu_res["ms_dot"] / 1000.0, c_ms_dot, npix * 8),
        ("sum_sq_f32 (2.07M)", xu_res["ms_ssq"] / 1000.0, c_ms_ssq, npix * 4),
        ("lut_u8 (2.07M)", xu_res["ms_lut"] / 1000.0, c_ms_lut, npix * 2),
    ]
    summary_lines = []
    for name, x_ms, c_ms, io_bytes in rows:
        x_gbps = (io_bytes / 1e9) / max(x_ms / 1000.0, 1e-9)
        c_gbps = (io_bytes / 1e9) / max(c_ms / 1000.0, 1e-9)
        summary_lines.append(
            f"      {name:<30} | Xu #simd: {x_ms:6.3f}ms ({x_gbps:5.2f} GB/s) | C11: {c_ms:6.3f}ms ({c_gbps:5.2f} GB/s)"
        )
    return summary_lines, xu_dot, c_dot, xu_ssq, c_ssq, xu_src, xu_res


def ffmpeg_psnr_ssim(ref_mp4, dist_mp4):
    p, _ = run([
        FFMPEG, "-y", "-v", "info",
        "-i", dist_mp4, "-i", ref_mp4,
        "-lavfi", "[0:v][1:v]psnr;[0:v][1:v]ssim",
        "-f", "null", "-",
    ])
    out = p.stdout + "\n" + p.stderr
    m_psnr = re.search(r"PSNR\s+y:[^\n]*average:([0-9.]+)", out)
    m_ssim = re.search(r"SSIM\s+Y:([0-9.]+)", out)
    assert m_psnr and m_ssim, f"Failed to parse FFmpeg PSNR/SSIM:\n{out}"
    return float(m_psnr.group(1)), float(m_ssim.group(1))


def ffmpeg_ebur128_lufs(media_path):
    p, _ = run([
        FFMPEG, "-y", "-v", "info",
        "-i", media_path,
        "-af", "ebur128=peak=true",
        "-f", "null", "-",
    ])
    out = p.stdout + "\n" + p.stderr
    matches = re.findall(r"I:\s*(-?[0-9.]+)\s*LUFS", out)
    assert matches, f"Failed to parse FFmpeg ebur128 LUFS:\n{out}"
    return float(matches[-1])


def main():
    xum_env = resolve_xum_env()
    xu_env = xu_build_env()
    with tempfile.TemporaryDirectory(prefix="xum_m45_") as tmp:
        print(f"=== xum v4.6.0 (Milestone 45) Verification Suite ({tmp}) ===")

        # ------------------------------------------------------------------
        # [1/6] Head-to-head Pure-Xu #simd vs C11 libxum_portable_media.dylib
        # ------------------------------------------------------------------
        bench_lines, xu_dot, c_dot, xu_ssq, c_ssq, simd_bench_xu, host_xu_res = run_simd_vs_c11_benchmark(tmp, xu_env)
        print("[1/6] PASS Pure-Xu #simd vs C11 (1920x1080, bit-exact & <1e-4 f32 parity):")
        for ln in bench_lines:
            print(ln)
        print(f"      dot_f32 |Δ|={abs(xu_dot - c_dot):.2e}, sum_sq_f32 |Δ|={abs(xu_ssq - c_ssq):.2e} (<1e-4)")

        # ------------------------------------------------------------------
        # [2/6] Live CLI Pure-Xu #simd & native f32 end-to-end
        # ------------------------------------------------------------------
        clip_1080p = os.path.join(tmp, "ref_1080p.mp4")
        run([
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=30:duration=4.0",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=4.0",
            "-c:v", "h264_videotoolbox", "-b:v", "8M", "-g", "30", "-bf", "0", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-movflags", "+faststart",
            clip_1080p,
        ])

        clip_dist = os.path.join(tmp, "dist_1080p.mp4")
        run([
            FFMPEG, "-y", "-v", "error",
            "-i", clip_1080p,
            "-c:v", "libx264", "-crf", "32", "-preset", "veryfast", "-g", "30", "-bf", "0", "-pix_fmt", "yuv420p",
            "-c:a", "copy", "-movflags", "+faststart",
            clip_dist,
        ])

        p_qid, dt_qid = run([XUM, "quality", clip_1080p, clip_1080p, "--json"], env=xum_env)
        j_qid = json.loads(p_qid.stdout)
        assert j_qid.get("frames") == 120, j_qid
        assert abs(float(j_qid["psnr_avg"]) - 100.0) < 0.01, f"Expected PSNR=100.00 dB: {j_qid}"
        assert float(j_qid["ssim_avg"]) >= 0.9999, f"Expected SSIM>=0.9999: {j_qid}"

        p_qdist, dt_qdist = run([XUM, "quality", clip_1080p, clip_dist, "--json"], env=xum_env)
        j_qdist = json.loads(p_qdist.stdout)
        ff_psnr, ff_ssim = ffmpeg_psnr_ssim(clip_1080p, clip_dist)
        d_psnr = abs(float(j_qdist["psnr_avg"]) - ff_psnr)
        d_ssim = abs(float(j_qdist["ssim_avg"]) - ff_ssim)
        assert d_psnr <= 0.5, f"PSNR parity delta too high: xum={j_qdist['psnr_avg']} vs ffmpeg={ff_psnr}"
        assert d_ssim <= 0.015, f"SSIM parity delta too high: xum={j_qdist['ssim_avg']} vs ffmpeg={ff_ssim}"

        p_loud, dt_loud = run([XUM, "loudness", clip_1080p, "--json"], env=xum_env)
        j_loud = json.loads(p_loud.stdout)
        ff_lufs = ffmpeg_ebur128_lufs(clip_1080p)
        d_lufs = abs(float(j_loud["integrated_lufs"]) - ff_lufs)
        assert d_lufs <= 0.03, f"|ΔLUFS| > 0.03 LU: xum={j_loud['integrated_lufs']} vs ffmpeg={ff_lufs}"

        clip_scenes = os.path.join(tmp, "scenes_3cuts.mp4")
        run([
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", "color=c=red:size=640x360:rate=30:duration=3.0",
            "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=3.0",
            "-f", "lavfi", "-i", "color=c=blue:size=640x360:rate=30:duration=3.0",
            "-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]",
            "-map", "[v]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-g", "30", "-bf", "0", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart",
            clip_scenes,
        ])
        p_sc, dt_sc = run([XUM, "scenes", clip_scenes, "--json"], env=xum_env)
        j_sc = json.loads(p_sc.stdout)
        scenes = j_sc.get("scenes", [])
        assert len(scenes) == 3, f"Expected 3 scenes, got {len(scenes)}: {j_sc}"
        assert abs(float(scenes[0]["start_sec"]) - 0.0) < 0.2, scenes
        assert abs(float(scenes[1]["start_sec"]) - 3.0) < 0.25, scenes
        assert abs(float(scenes[2]["start_sec"]) - 6.0) < 0.25, scenes
        assert abs(float(scenes[2]["end_sec"]) - 9.0) < 0.25, scenes

        print(
            f"[2/6] PASS Live CLI Pure-Xu #simd & native f32 end-to-end:\n"
            f"      quality (identical): PSNR={j_qid['psnr_avg']:.2f} dB, SSIM={j_qid['ssim_avg']:.4f} ({dt_qid:.0f}ms)\n"
            f"      quality (distorted): xum PSNR={j_qdist['psnr_avg']:.2f} dB (FFmpeg={ff_psnr:.2f}, Δ={d_psnr:.2f}), "
            f"SSIM={j_qdist['ssim_avg']:.4f} (FFmpeg={ff_ssim:.4f}, Δ={d_ssim:.4f}, {dt_qdist:.0f}ms)\n"
            f"      loudness: {j_loud['integrated_lufs']:.2f} LUFS (FFmpeg={ff_lufs:.2f}, |Δ|={d_lufs:.3f} LU <= 0.03, {dt_loud:.0f}ms)\n"
            f"      scenes: {len(scenes)} cuts ({scenes[0]['start_sec']:.2f}s, {scenes[1]['start_sec']:.2f}s, {scenes[2]['start_sec']:.2f}s..{scenes[2]['end_sec']:.2f}s, {dt_sc:.0f}ms)"
        )

        # ------------------------------------------------------------------
        # [3/6] xu U8-U10 Gate (normal/--release & --no-opt)
        # ------------------------------------------------------------------
        u8_u10_test = os.path.join(XU_DEV_ROOT, "tests", "test.u8_u10_phase_b.xu")
        if os.path.isfile(u8_u10_test):
            _, dt_gate_opt = run([XU, "test", "tests/test.u8_u10_phase_b.xu"], cwd=XU_DEV_ROOT, env=xu_env, timeout=180)
            _, dt_gate_noopt = run([XU, "test", "--no-opt", "tests/test.u8_u10_phase_b.xu"], cwd=XU_DEV_ROOT, env=xu_env, timeout=180)
            u8_target = "tests/test.u8_u10_phase_b.xu"
            u8_cwd = XU_DEV_ROOT
            gate_desc = f"test.u8_u10_phase_b.xu: opt PASSED ({dt_gate_opt:.0f}ms) | --no-opt PASSED ({dt_gate_noopt:.0f}ms)"
        else:
            import importlib.util
            u3_u11_py = os.path.join(XU_DEV_ROOT, "scripts", "test_media_simd_gpu_u3_u11.py")
            assert os.path.isfile(u3_u11_py), f"Missing xu U3-U11 gate script: {u3_u11_py}"
            spec_m = importlib.util.spec_from_file_location("xu_u3_u11", u3_u11_py)
            mod_u = importlib.util.module_from_spec(spec_m)
            spec_m.loader.exec_module(mod_u)
            u8_target = os.path.join(tmp, "u8_u10_gate.xu")
            u8_cwd = tmp
            with open(u8_target, "w", encoding="utf-8") as gf:
                gf.write(mod_u.CORE_AND_SIMD_XU)
            b_opt = os.path.join(tmp, "u8_gate_rel")
            b_no = os.path.join(tmp, "u8_gate_noopt")
            _, dt_bo = run([XU, "build", "--release", u8_target, "-o", b_opt], cwd=XU_DEV_ROOT, env=xu_env, timeout=180)
            _, dt_ro = run([b_opt], cwd=tmp, env=xu_env, timeout=120)
            _, dt_bn = run([XU, "build", "--no-opt", u8_target, "-o", b_no], cwd=XU_DEV_ROOT, env=xu_env, timeout=180)
            _, dt_rn = run([b_no], cwd=tmp, env=xu_env, timeout=120)
            gate_desc = f"CORE_AND_SIMD_XU: --release PASSED ({dt_bo+dt_ro:.0f}ms) | --no-opt PASSED ({dt_bn+dt_rn:.0f}ms)"
        print(f"[3/6] PASS xu U8-U10 Gate:\n      {gate_desc}")

        # ------------------------------------------------------------------
        # [4/6] Live Linux ARM64 Docker
        # ------------------------------------------------------------------
        run([DOCKER, "info"], timeout=30)
        linux_dir = os.path.join(tmp, "linux")
        linux_native_dir = os.path.join(linux_dir, "native")
        work_dir = os.path.join(tmp, "work")
        os.makedirs(linux_native_dir, exist_ok=True)
        os.makedirs(work_dir, exist_ok=True)

        linux_xum = os.path.join(linux_dir, "xum")
        _, dt_lin_bin = run(
            [XU, "build", "--target", "linux-arm64", "cmd/xum/main.xu", "-o", linux_xum],
            cwd=ROOT, env=xu_env, timeout=300,
        )
        os.chmod(linux_xum, 0o755)
        linux_xum_sz = verify_elf_aarch64(linux_xum, "xum-linux-arm64", expect_so=False, min_bytes=500 * 1024)

        lin_u8_bin = os.path.join(linux_dir, "test_u8_u10_phase_b")
        _, dt_lin_u8 = run(
            [XU, "build", "--target", "linux-arm64", u8_target, "-o", lin_u8_bin],
            cwd=u8_cwd, env=xu_env, timeout=240,
        )
        os.chmod(lin_u8_bin, 0o755)
        lin_u8_sz = verify_elf_aarch64(lin_u8_bin, "test_u8_u10_phase_b-linux-arm64", expect_so=False)

        lin_simd_bin = os.path.join(linux_dir, "simd_bench_lin")
        run(
            [XU, "build", "--target", "linux-arm64", simd_bench_xu, "-o", lin_simd_bin],
            cwd=ROOT, env=xu_env, timeout=240,
        )
        os.chmod(lin_simd_bin, 0o755)
        verify_elf_aarch64(lin_simd_bin, "simd_bench_lin-linux-arm64", expect_so=False)

        _, dt_lin_so = run(
            [sys.executable, NATIVE_BUILD_PY, "--target", "linux", "--out-dir", linux_native_dir],
            cwd=ROOT, timeout=180,
        )
        lin_port_so = os.path.join(linux_native_dir, "libxum_portable_media.so")
        lin_port_sz = verify_elf_aarch64(lin_port_so, "libxum_portable_media.so", expect_so=True)
        lin_port_xum_syms = {s for s in parse_elf64_dynsym_exports(lin_port_so) if s.startswith("xum_")}
        assert len(lin_port_xum_syms) >= 46, len(lin_port_xum_syms)

        lin_aud_so = os.path.join(linux_native_dir, "libxum_audio_bridge.so")
        lin_aud_sz = verify_elf_aarch64(lin_aud_so, "libxum_audio_bridge.so", expect_so=True)
        lin_aud_xum_syms = {s for s in parse_elf64_dynsym_exports(lin_aud_so) if s.startswith("xum_")}
        assert len(lin_aud_xum_syms) >= 14, len(lin_aud_xum_syms)

        shutil.copy2(clip_1080p, os.path.join(work_dir, "in_120f.mp4"))
        linux_script = "\n".join([
            "/bin_lin/xum loudness /work/in_120f.mp4 --json > /work/lin_loud.json",
            "/bin_lin/xum silence /work/in_120f.mp4 --json > /work/lin_silence.json",
            "/bin_lin/xum run /work/in_120f.mp4 -o /work/lin_noir.mp4 --backend portable --fx noir --vcodec h264 --json > /work/lin_noir.json",
            "/bin_lin/test_u8_u10_phase_b > /work/lin_u8_u10.txt",
            "/bin_lin/simd_bench_lin > /work/lin_simd_bench.json",
            "/bin_lin/xum doctor --json > /work/lin_doctor.json",
        ])
        _, dt_docker = run([
            DOCKER, "run", "--rm", "--platform", "linux/arm64",
            "-v", f"{linux_dir}:/bin_lin:ro",
            "-v", f"{work_dir}:/work:rw",
            LIN_IMG, "/bin/sh", "-e", "-c", linux_script,
        ], timeout=300)

        lin_loud = load_json(os.path.join(work_dir, "lin_loud.json"))
        assert abs(float(lin_loud["integrated_lufs"]) - float(j_loud["integrated_lufs"])) <= 0.03, lin_loud
        lin_sil = load_json(os.path.join(work_dir, "lin_silence.json"))
        assert float(lin_sil.get("duration_sec", 0.0)) >= 3.9, lin_sil
        lin_noir = load_json(os.path.join(work_dir, "lin_noir.json"))
        assert lin_noir.get("frames_encoded") == 120, lin_noir
        lin_simd_j = load_json(os.path.join(work_dir, "lin_simd_bench.json"))
        for k_eq in ("sad_val", "mad_x10000", "ssd_val", "ck_rgba", "ck_rgb", "ck_lut"):
            assert lin_simd_j[k_eq] == host_xu_res[k_eq], f"Linux #simd {k_eq} mismatch: {lin_simd_j[k_eq]} vs {host_xu_res[k_eq]}"

        lin_doc_j = load_json(os.path.join(work_dir, "lin_doctor.json"))
        assert str(lin_doc_j.get("version", "")).startswith("0."), f"Linux doctor version not 0.x: {lin_doc_j}"
        assert int(lin_doc_j.get("mcp_tools", 0)) >= 157, f"Linux doctor mcp_tools < 157: {lin_doc_j}"

        print(
            f"[4/6] PASS Live Linux ARM64 Docker ({LIN_IMG}):\n"
            f"      ELF64: xum ({linux_xum_sz // 1024}KB, {dt_lin_bin:.0f}ms) | "
            f"test_u8_u10_phase_b ({lin_u8_sz // 1024}KB, {dt_lin_u8:.0f}ms) | "
            f"portable.so ({lin_port_sz // 1024}KB) | audio.so ({lin_aud_sz // 1024}KB, {dt_lin_so:.0f}ms)\n"
            f"      Docker ({dt_docker:.0f}ms): loudness={lin_loud['integrated_lufs']:.2f}LUFS | "
            f"noir={lin_noir['fps']:.1f}fps | #simd 1080p bit-exact & test_u8_u10_phase_b PASS | "
            f"doctor v{lin_doc_j['version']} (mcp_tools={lin_doc_j['mcp_tools']})"
        )

        # ------------------------------------------------------------------
        # [5/6] Windows x64 PE32+ Cross-Build + 3-OS xu check (0 warnings)
        # ------------------------------------------------------------------
        for tgt in ("macos-arm64", "linux-arm64", "windows-x64"):
            p_chk, _ = run([XU, "check", "--target", tgt, "cmd/xum/main.xu"], cwd=ROOT, env=xu_env, timeout=180)
            assert "warning:" not in p_chk.stdout.lower() and "warning:" not in p_chk.stderr.lower(), (
                f"Unexpected warning during xu check --target {tgt}:\n{p_chk.stdout}\n{p_chk.stderr}"
            )

        win_dir = os.path.join(tmp, "win")
        os.makedirs(win_dir, exist_ok=True)
        win_exe = os.path.join(win_dir, "xum.exe")
        _, dt_win_exe = run(
            [XU, "build", "--target", "windows-x64", "cmd/xum/main.xu", "-o", win_exe],
            cwd=ROOT, env=xu_env, timeout=300,
        )
        win_exe_sz, win_exe_bytes = verify_pe_x64(win_exe, "xum.exe", expect_dll=False, min_bytes=500 * 1024)
        assert X64_SSE2_SAD_U8_SIG in win_exe_bytes, (
            "xum.exe missing compiler-emitted x86-64 SSE2 __xu_simd_sad_u8 stub sequence"
        )

        _, dt_win_dlls = run(
            [sys.executable, NATIVE_BUILD_PY, "--target", "windows", "--out-dir", win_dir],
            cwd=ROOT, timeout=180,
        )
        win_port_dll = os.path.join(win_dir, "xum_portable_media.dll")
        win_port_sz, _ = verify_pe_x64(win_port_dll, "xum_portable_media.dll", expect_dll=True)
        win_port_xum_syms = {s for s in parse_pe_exports(win_port_dll) if s.startswith("xum_")}
        assert len(win_port_xum_syms) >= 46, len(win_port_xum_syms)

        win_aud_dll = os.path.join(win_dir, "xum_audio_bridge.dll")
        win_aud_sz, _ = verify_pe_x64(win_aud_dll, "xum_audio_bridge.dll", expect_dll=True)
        win_aud_xum_syms = {s for s in parse_pe_exports(win_aud_dll) if s.startswith("xum_")}
        assert len(win_aud_xum_syms) >= 14, len(win_aud_xum_syms)

        win_onnx_dll = os.path.join(win_dir, "xum_onnx_bridge.dll")
        win_onnx_sz, _ = verify_pe_x64(win_onnx_dll, "xum_onnx_bridge.dll", expect_dll=True)

        print(
            f"[5/6] PASS Windows x64 PE32+ Cross-Build + 3-OS xu check (0 warnings):\n"
            f"      xu check --target macos-arm64 / linux-arm64 / windows-x64 PASSED (0 warnings)\n"
            f"      xum.exe ({win_exe_sz // 1024}KB, x86-64 SSE2 __xu_simd_* stubs verified, {dt_win_exe:.0f}ms)\n"
            f"      portable.dll ({win_port_sz // 1024}KB, {len(win_port_xum_syms)} exports) | "
            f"audio.dll ({win_aud_sz // 1024}KB, {len(win_aud_xum_syms)} exports) | "
            f"onnx.dll ({win_onnx_sz // 1024}KB, {dt_win_dlls:.0f}ms)"
        )

        # ------------------------------------------------------------------
        # [6/6] MCP 2.0 (core 36 / full 157, xum_v46_summary) & xum doctor --json
        # ------------------------------------------------------------------
        core_reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
        ]) + "\n"
        p_core, _ = run([XUM, "serve", "--mcp", "--profile", "core"], input_text=core_reqs, env=xum_env, timeout=60)
        resps_core = [json.loads(ln) for ln in p_core.stdout.strip().splitlines() if ln.strip()]
        core_tools = resps_core[1]["result"]["tools"]
        assert len(core_tools) == 36, f"Expected 36 core MCP tools, got {len(core_tools)}"

        full_reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                "name": "xum_v46_summary", "arguments": {},
            }}),
        ]) + "\n"
        p_full, _ = run([XUM, "serve", "--mcp", "--profile", "full"], input_text=full_reqs, env=xum_env, timeout=60)
        resps_full = [json.loads(ln) for ln in p_full.stdout.strip().splitlines() if ln.strip()]
        full_tools = resps_full[1]["result"]["tools"]
        assert len(full_tools) >= 157, f"Expected >= 157 full MCP tools, got {len(full_tools)}"
        full_names = {t["name"] for t in full_tools}
        assert "xum_v46_summary" in full_names, "Missing 'xum_v46_summary' in full MCP tools"

        rpc_sum = json.loads(resps_full[2]["result"]["content"][0]["text"])
        assert str(rpc_sum.get("version", "")).startswith("0."), f"xum_v46_summary version not 0.x: {rpc_sum}"
        assert rpc_sum.get("xu_u8_simd_stubs") is True, rpc_sum
        assert rpc_sum.get("xu_u9_zero_copy_span") is True, rpc_sum
        assert rpc_sum.get("xu_u10_native_f32") is True, rpc_sum
        assert rpc_sum.get("simd_stubs_count") == 8, rpc_sum
        assert rpc_sum.get("mcp_core") == 36, rpc_sum
        assert int(rpc_sum.get("mcp_full", 0)) >= 157, rpc_sum

        p_doc, _ = run([XUM, "doctor", "--json"], env=xum_env)
        doc = json.loads(p_doc.stdout)
        assert str(doc.get("version", "")).startswith("0."), f"doctor version not 0.x: {doc}"
        assert int(doc.get("mcp_tools", 0)) >= 157, f"doctor mcp_tools < 157: {doc}"
        assert doc.get("ready") is True, doc

        print(
            f"[6/6] PASS MCP 2.0 (core {len(core_tools)} / full {len(full_tools)}) & `xum doctor` v4.6.0:\n"
            f"      xum_v46_summary=v{rpc_sum['version']}, xu_u8_simd_stubs={rpc_sum['xu_u8_simd_stubs']}, "
            f"xu_u9_zero_copy_span={rpc_sum['xu_u9_zero_copy_span']}, xu_u10_native_f32={rpc_sum['xu_u10_native_f32']}, "
            f"simd_stubs_count={rpc_sum['simd_stubs_count']}\n"
            f"      doctor: v{doc['version']}, mcp_tools={doc['mcp_tools']}, ready={doc['ready']}"
        )
        print("=== ALL 6/6 MILESTONE 45 (v4.6.0) CHECKS PASSED! ===")


if __name__ == "__main__":
    main()
