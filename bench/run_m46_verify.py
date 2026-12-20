#!/usr/bin/env python3
"""
Milestone 46 (`v0.1.0`) xu-dev U11 Cross-Platform Headless #gpu Compute, 3D LUT & External Video Surface Verification Suite:
  [1/6] Live headless `#gpu` 1-Pass 1080p (1920x1080, 33^3 3D LUT + grade + sharpen + vignette + overlay) compute benchmark on macOS (`xum gpu-compute --bench`) + CPU parity (`max_luma_delta <= 2`)
  [2/6] Live CLI `xum gpu-compute <input.mp4> -o <out.mp4> --lut-preset teal-orange --sharpen 0.4 --vignette 0.3 --json` end-to-end transcode verified with `ffprobe` & `xum probe`
  [3/6] `xu-dev` U11 gate (`tests/test.u11_gpu_video_compute.xu` normal & `--no-opt`, verifying Metal 3D LUT + real IOSurface compute)
  [4/6] Live Linux ARM64 Docker (`mcr.microsoft.com/playwright:v1.64.1-noble`): build Linux `xum` (`--target linux-arm64` + C11 libs), `xum gpu-compute --caps --json`, `xum shader --backend d3d12|vulkan|webgpu`, standalone Linux ELF64 `test_u11_gpu_video_compute`, and `xum doctor --json` (`v0.1.0`, `mcp_tools=158`)
  [5/6] Windows x64 PE32+ cross-build (`xum.exe` + 3 DLLs) + 3-OS `xu check cmd/xum/main.xu` (`macos-arm64`, `linux-arm64`, `windows-x64`, 0 warnings)
  [6/6] MCP 2.0 (`core 36 / full 158`, `xum_v50_summary`) & `xum doctor --json` (`version=="0.1.0"`, `ready==True`, `gpu_compute==True`)
"""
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
OBJDUMP_WIN = shutil.which("x86_64-w64-mingw32-objdump") or "/opt/homebrew/bin/x86_64-w64-mingw32-objdump"
DOCKER = shutil.which("docker") or "/usr/local/bin/docker"

LIN_IMG = "mcr.microsoft.com/playwright:v1.64.1-noble"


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


def load_text(path):
    assert os.path.isfile(path), f"Expected text file missing: {path}"
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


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


def main():
    xum_env = resolve_xum_env()
    xu_env = xu_build_env()
    with tempfile.TemporaryDirectory(prefix="xum_m46_") as tmp:
        print(f"=== xum v0.1.0 (Milestone 46) Verification Suite ({tmp}) ===")

        # ------------------------------------------------------------------
        # [1/6] Live headless #gpu 1-Pass 1080p (33^3 3D LUT + grade + sharpen + vignette + overlay)
        # ------------------------------------------------------------------
        p_caps, dt_caps = run([XUM, "gpu-compute", "--caps", "--json"], env=xum_env)
        j_caps = json.loads(p_caps.stdout)
        assert j_caps.get("available") is True, f"Expected headless #gpu available on macOS: {j_caps}"
        assert j_caps.get("headless") is True, j_caps
        assert j_caps.get("backend_id") == "metal", j_caps
        assert j_caps.get("supports_nv12_storage") is True, j_caps
        assert j_caps.get("supports_p010_storage") is True, j_caps
        assert j_caps.get("supports_lut3d_rgba8") is True, j_caps

        p_bench, dt_bench = run([
            XUM, "gpu-compute", "--bench",
            "--width", "1920", "--height", "1080", "--frames", "30",
            "--lut-preset", "teal-orange", "--sharpen", "0.4", "--vignette", "0.2",
            "--overlay-badge", "--json",
        ], env=xum_env)
        j_bench = json.loads(p_bench.stdout)
        assert j_bench.get("available") is True, j_bench
        assert j_bench.get("backend") == "metal", j_bench
        assert j_bench.get("width") == 1920 and j_bench.get("height") == 1080, j_bench
        assert j_bench.get("frames") == 30, j_bench
        assert j_bench.get("lut_size") == 33, j_bench
        assert int(j_bench.get("max_luma_delta", 999)) <= 2, f"CPU parity delta > 2: {j_bench}"
        assert float(j_bench.get("fps", 0.0)) > 0.0, j_bench
        targets = j_bench.get("shader_targets", [])
        assert len(targets) >= 7, j_bench

        print(
            f"[1/6] PASS Headless #gpu 1-Pass 1080p Compute Benchmark ({j_bench['backend']}):\n"
            f"      1920x1080 x {j_bench['frames']}f (33^3 LUT + sharpen + vignette + overlay): "
            f"avg_gpu={j_bench['avg_gpu_ms']:.3f}ms, total={j_bench['total_ms']:.1f}ms, "
            f"fps={j_bench['fps']:.1f}, max_luma_delta={j_bench['max_luma_delta']} (<=2), "
            f"targets={len(targets)} ({dt_bench:.0f}ms)"
        )

        # ------------------------------------------------------------------
        # [2/6] Live CLI xum gpu-compute <input.mp4> -o <out.mp4> transcode
        # ------------------------------------------------------------------
        clip_in = os.path.join(tmp, "in_1080p.mp4")
        run([
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=30:duration=2.0",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2.0",
            "-c:v", "h264_videotoolbox", "-b:v", "6M", "-g", "30", "-bf", "0", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-movflags", "+faststart",
            clip_in,
        ])

        clip_out = os.path.join(tmp, "out_gpu_1080p.mp4")
        p_vid, dt_vid = run([
            XUM, "gpu-compute", clip_in, "-o", clip_out,
            "--lut-preset", "teal-orange", "--sharpen", "0.4", "--vignette", "0.3", "--json",
        ], env=xum_env, timeout=180)
        j_vid = json.loads(p_vid.stdout)
        assert j_vid.get("backend") == "metal", j_vid
        assert j_vid.get("width") == 1920 and j_vid.get("height") == 1080, j_vid
        assert int(j_vid.get("frames", 0)) >= 60, j_vid
        assert j_vid.get("lut_preset") == "teal-orange", j_vid
        assert int(j_vid.get("output_bytes", 0)) > 10000, j_vid
        assert float(j_vid.get("fps", 0.0)) > 0.0, j_vid

        p_dec, _ = run([FFMPEG, "-v", "error", "-i", clip_out, "-f", "null", "-"])
        assert p_dec.stderr.strip() == "", f"FFmpeg decode errors on {clip_out}:\n{p_dec.stderr}"

        p_ffp, _ = run([
            FFPROBE, "-v", "error", "-show_format", "-show_streams", "-of", "json", clip_out,
        ])
        j_ffp = json.loads(p_ffp.stdout)
        vstreams = [s for s in j_ffp.get("streams", []) if s.get("codec_type") == "video"]
        assert len(vstreams) == 1, j_ffp
        assert vstreams[0].get("width") == 1920 and vstreams[0].get("height") == 1080, vstreams[0]
        assert int(vstreams[0].get("nb_frames", 0)) >= 60, vstreams[0]

        p_xprobe, _ = run([XUM, "probe", clip_out, "--json"], env=xum_env)
        j_xprobe = json.loads(p_xprobe.stdout)
        assert j_xprobe.get("faststart") is True, j_xprobe
        xv = [s for s in j_xprobe.get("streams", []) if s.get("kind") == "video"]
        assert len(xv) == 1 and xv[0].get("width") == 1920 and xv[0].get("height") == 1080, xv

        print(
            f"[2/6] PASS Live CLI `xum gpu-compute` End-to-End Transcode:\n"
            f"      {j_vid['frames']}f ({j_vid['width']}x{j_vid['height']}, lut={j_vid['lut_preset']}) "
            f"@ {j_vid['fps']:.1f} fps (gpu={j_vid['gpu_ms']:.1f}ms, {j_vid['output_bytes'] // 1024}KB) | "
            f"ffprobe & xum probe verified ({dt_vid:.0f}ms)"
        )

        # ------------------------------------------------------------------
        # [3/6] xu U11 Gate (normal/--release & --no-opt)
        # ------------------------------------------------------------------
        u11_test = os.path.join(XU_DEV_ROOT, "tests", "test.u11_gpu_video_compute.xu")
        if os.path.isfile(u11_test):
            p_u11_opt, dt_u11_opt = run(
                [XU, "test", "tests/test.u11_gpu_video_compute.xu"],
                cwd=XU_DEV_ROOT, env=xu_env, timeout=180,
            )
            p_u11_noopt, dt_u11_noopt = run(
                [XU, "test", "--no-opt", "tests/test.u11_gpu_video_compute.xu"],
                cwd=XU_DEV_ROOT, env=xu_env, timeout=180,
            )
            u11_target = "tests/test.u11_gpu_video_compute.xu"
            u11_cwd = XU_DEV_ROOT
            u11_desc = f"test.u11_gpu_video_compute.xu: opt PASSED ({dt_u11_opt:.0f}ms) | --no-opt PASSED ({dt_u11_noopt:.0f}ms)"
        else:
            import importlib.util
            u3_u11_py = os.path.join(XU_DEV_ROOT, "scripts", "test_media_simd_gpu_u3_u11.py")
            assert os.path.isfile(u3_u11_py), f"Missing xu U3-U11 gate script: {u3_u11_py}"
            spec_m = importlib.util.spec_from_file_location("xu_u3_u11", u3_u11_py)
            mod_u = importlib.util.module_from_spec(spec_m)
            spec_m.loader.exec_module(mod_u)
            u11_target = os.path.join(tmp, "u11_gpu_gate.xu")
            u11_cwd = tmp
            with open(u11_target, "w", encoding="utf-8") as gf:
                gf.write(mod_u.U11_GPU_XU)
            b_opt = os.path.join(tmp, "u11_gate_rel")
            b_no = os.path.join(tmp, "u11_gate_noopt")
            _, dt_bo = run([XU, "build", "--release", u11_target, "-o", b_opt], cwd=XU_DEV_ROOT, env=xu_env, timeout=180)
            _, dt_ro = run([b_opt], cwd=tmp, env=xu_env, timeout=120)
            _, dt_bn = run([XU, "build", "--no-opt", u11_target, "-o", b_no], cwd=XU_DEV_ROOT, env=xu_env, timeout=180)
            _, dt_rn = run([b_no], cwd=tmp, env=xu_env, timeout=120)
            u11_desc = f"U11_GPU_XU: --release PASSED ({dt_bo+dt_ro:.0f}ms) | --no-opt PASSED ({dt_bn+dt_rn:.0f}ms)"
        print(
            f"[3/6] PASS xu U11 Gate (Metal 3D LUT + IOSurface compute):\n"
            f"      {u11_desc}"
        )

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

        lin_u11_bin = os.path.join(linux_dir, "test_u11_gpu_video_compute")
        _, dt_lin_u11 = run(
            [XU, "build", "--target", "linux-arm64", u11_target, "-o", lin_u11_bin],
            cwd=u11_cwd, env=xu_env, timeout=240,
        )
        os.chmod(lin_u11_bin, 0o755)
        lin_u11_sz = verify_elf_aarch64(lin_u11_bin, "test_u11_gpu_video_compute-linux-arm64", expect_so=False)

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

        linux_script = "\n".join([
            "/bin_lin/xum gpu-compute --caps --json > /work/lin_caps.json",
            "/bin_lin/xum shader --backend d3d12 > /work/lin_d3d12.hlsl",
            "/bin_lin/xum shader --backend vulkan > /work/lin_vulkan.glsl",
            "/bin_lin/xum shader --backend webgpu > /work/lin_webgpu.wgsl",
            "/bin_lin/test_u11_gpu_video_compute > /work/lin_u11.txt",
            "/bin_lin/xum doctor --json > /work/lin_doctor.json",
        ])
        _, dt_docker = run([
            DOCKER, "run", "--rm", "--platform", "linux/arm64",
            "-v", f"{linux_dir}:/bin_lin:ro",
            "-v", f"{work_dir}:/work:rw",
            LIN_IMG, "/bin/sh", "-e", "-c", linux_script,
        ], timeout=300)

        lin_caps = load_json(os.path.join(work_dir, "lin_caps.json"))
        assert isinstance(lin_caps.get("available"), bool), lin_caps
        assert "backend_id" in lin_caps and "external_surface_kind" in lin_caps, lin_caps

        hlsl_txt = load_text(os.path.join(work_dir, "lin_d3d12.hlsl"))
        assert "[numthreads(16, 16, 1)]" in hlsl_txt and "xum_fused_kernel" in hlsl_txt, hlsl_txt[:300]
        glsl_txt = load_text(os.path.join(work_dir, "lin_vulkan.glsl"))
        assert "#version 450" in glsl_txt and "void main()" in glsl_txt and "local_size_x = 16" in glsl_txt, glsl_txt[:300]
        wgsl_txt = load_text(os.path.join(work_dir, "lin_webgpu.wgsl"))
        assert "@compute @workgroup_size(16, 16, 1)" in wgsl_txt and "xum_fused_kernel" in wgsl_txt, wgsl_txt[:300]

        lin_u11_txt = load_text(os.path.join(work_dir, "lin_u11.txt"))
        assert (
            "U11 GPU 3D LUT + external video surface compute pipeline passed!" in lin_u11_txt
            or "PASS: U11 GPU layout/video/headless gate" in lin_u11_txt
        ), lin_u11_txt

        exp_ver = re.search(r"^version:\s*!ver\s+([^\s]+)$", load_text(os.path.join(ROOT, "xu.xun")), re.MULTILINE).group(1)
        lin_doc_j = load_json(os.path.join(work_dir, "lin_doctor.json"))
        assert lin_doc_j.get("version") == exp_ver, f"Linux doctor version != {exp_ver}: {lin_doc_j}"
        assert lin_doc_j.get("mcp_tools", 0) >= 158, f"Linux doctor mcp_tools < 158: {lin_doc_j}"
        assert isinstance(lin_doc_j.get("gpu_compute"), bool), lin_doc_j

        print(
            f"[4/6] PASS Live Linux ARM64 Docker ({LIN_IMG}):\n"
            f"      ELF64: xum ({linux_xum_sz // 1024}KB, {dt_lin_bin:.0f}ms) | "
            f"test_u11 ({lin_u11_sz // 1024}KB, {dt_lin_u11:.0f}ms) | "
            f"portable.so ({lin_port_sz // 1024}KB) | audio.so ({lin_aud_sz // 1024}KB, {dt_lin_so:.0f}ms)\n"
            f"      Docker ({dt_docker:.0f}ms): gpu-compute caps(available={lin_caps['available']}, backend={lin_caps['backend_id']}) | "
            f"shaders(hlsl={len(hlsl_txt)}B, glsl={len(glsl_txt)}B, wgsl={len(wgsl_txt)}B) | "
            f"test_u11 PASS | doctor v{lin_doc_j['version']} (mcp_tools={lin_doc_j['mcp_tools']})"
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
        win_exe_sz, _ = verify_pe_x64(win_exe, "xum.exe", expect_dll=False, min_bytes=500 * 1024)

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
            f"      xum.exe ({win_exe_sz // 1024}KB, {dt_win_exe:.0f}ms) | "
            f"portable.dll ({win_port_sz // 1024}KB, {len(win_port_xum_syms)} exports) | "
            f"audio.dll ({win_aud_sz // 1024}KB, {len(win_aud_xum_syms)} exports) | "
            f"onnx.dll ({win_onnx_sz // 1024}KB, {dt_win_dlls:.0f}ms)"
        )

        # ------------------------------------------------------------------
        # [6/6] MCP 2.0 (core 36 / full 158, xum_v50_summary) & xum doctor --json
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
                "name": "xum_v50_summary", "arguments": {},
            }}),
        ]) + "\n"
        p_full, _ = run([XUM, "serve", "--mcp", "--profile", "full"], input_text=full_reqs, env=xum_env, timeout=60)
        resps_full = [json.loads(ln) for ln in p_full.stdout.strip().splitlines() if ln.strip()]
        full_tools = resps_full[1]["result"]["tools"]
        assert len(full_tools) >= 158, f"Expected >=158 full MCP tools, got {len(full_tools)}"
        full_names = {t["name"] for t in full_tools}
        assert "xum_v50_summary" in full_names, "Missing 'xum_v50_summary' in full MCP tools"

        rpc_sum = json.loads(resps_full[2]["result"]["content"][0]["text"])
        assert rpc_sum.get("version") == exp_ver, f"xum_v50_summary version != {exp_ver}: {rpc_sum}"
        assert rpc_sum.get("xu_u11_headless_gpu") is True, rpc_sum
        assert rpc_sum.get("xu_u11_texture3d") is True, rpc_sum
        assert rpc_sum.get("xu_u11_external_surface") is True, rpc_sum
        assert rpc_sum.get("shader_targets") == ["msl", "spirv", "dxil", "wgsl"], rpc_sum
        assert rpc_sum.get("mcp_core") == len(core_tools) == 36, rpc_sum
        assert rpc_sum.get("mcp_full") == len(full_tools), rpc_sum

        p_doc, _ = run([XUM, "doctor", "--json"], env=xum_env)
        doc = json.loads(p_doc.stdout)
        assert doc.get("version") == exp_ver, f"doctor version != {exp_ver}: {doc}"
        assert doc.get("mcp_tools") == len(full_tools), f"doctor mcp_tools != {len(full_tools)}: {doc}"
        assert doc.get("ready") is True, doc
        assert doc.get("gpu_compute") is True, doc

        print(
            f"[6/6] PASS MCP 2.0 (core {len(core_tools)} / full {len(full_tools)}) & `xum doctor` v0.1.0:\n"
            f"      xum_v50_summary=v{rpc_sum['version']}, xu_u11_headless_gpu={rpc_sum['xu_u11_headless_gpu']}, "
            f"xu_u11_texture3d={rpc_sum['xu_u11_texture3d']}, xu_u11_external_surface={rpc_sum['xu_u11_external_surface']}, "
            f"targets={rpc_sum['shader_targets']}\n"
            f"      doctor: v{doc['version']}, mcp_tools={doc['mcp_tools']}, ready={doc['ready']}, gpu_compute={doc['gpu_compute']}"
        )
        print("=== ALL 6/6 MILESTONE 46 (v0.1.0) CHECKS PASSED! ===")


if __name__ == "__main__":
    main()
