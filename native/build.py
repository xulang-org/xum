#!/usr/bin/env python3
"""Build xum native bridges for macOS, Linux, and Windows (native + cross-compile).

Usage:
  python3 native/build.py [--target host|macos|linux|windows] [--out-dir <dir>]

Targets:
  macos   -> libxum_apple_media.dylib, libxum_av1_plugin.dylib (optional),
             libxum_audio_bridge.dylib, libxum_portable_media.dylib,
             libxum_onnx_bridge.dylib
  linux   -> libxum_portable_media.so, libxum_onnx_bridge.so,
             libxum_audio_bridge.so, libxum_av1_plugin.so (optional)
  windows -> xum_portable_media.dll, xum_onnx_bridge.dll,
             xum_audio_bridge.dll, xum_av1_plugin.dll (optional)
"""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent

APPLE_MEDIA_SRCS = [
    HERE / "videotoolbox" / "xum_apple_media.m",
    HERE / "videotoolbox" / "xum_metal_abr.m",
    HERE / "videotoolbox" / "xum_metal_dual.m",
    HERE / "videotoolbox" / "xum_metal_proc.m",
    HERE / "videotoolbox" / "xum_metal_grid.m",
    HERE / "videotoolbox" / "xum_metal_motion.m",
    HERE / "videotoolbox" / "xum_metal_nle.m",
    HERE / "videotoolbox" / "xum_metal_decode.m",
    HERE / "videotoolbox" / "xum_apple_shared.m",
    HERE / "videotoolbox" / "xum_apple_capture.m",
    HERE / "videotoolbox" / "xum_apple_live_enc.m",
]
APPLE_MEDIA_FRAMEWORKS = [
    "Foundation",
    "AVFoundation",
    "CoreAudio",
    "ScreenCaptureKit",
    "Metal",
    "VideoToolbox",
    "CoreMedia",
    "CoreVideo",
    "IOSurface",
    "CoreGraphics",
    "CoreText",
]
APPLE_AI_SRCS = [
    HERE / "videotoolbox" / "xum_metal_vision.m",
    HERE / "videotoolbox" / "xum_metal_coreml.m",
    HERE / "videotoolbox" / "xum_apple_shared.m",
]
APPLE_AI_FRAMEWORKS = [
    "Foundation",
    "Metal",
    "VideoToolbox",
    "CoreMedia",
    "CoreVideo",
    "IOSurface",
    "CoreGraphics",
    "Vision",
    "CoreML",
]

AV1_SRC = HERE / "av1" / "xum_av1_plugin.c"
AUDIO_SRC = HERE / "audio" / "xum_audio_bridge.c"
WHISPER_SRC = HERE / "audio" / "xum_whisper_bridge.c"
SOUND_AI_SRC = HERE / "audio" / "xum_sound_ai.m"
PORTABLE_DIR = HERE / "portable"
PORTABLE_SRC = PORTABLE_DIR / "xum_portable_media.c"
PORTABLE_VIDEO_SRC = PORTABLE_DIR / "xum_portable_video.c"
PORTABLE_IMG_SRC = PORTABLE_DIR / "xum_portable_img.c"
PORTABLE_CAPTURE_SRC = PORTABLE_DIR / "xum_portable_capture.c"
AI_DIR = HERE / "ai"
ONNX_SRC = AI_DIR / "xum_onnx_bridge.c"

WARN_FLAGS = ["-O3", "-Wall", "-Wextra", "-Wno-unused-parameter"]


def require_file(path: Path, label: str):
    if not path.is_file():
        raise FileNotFoundError(f"Missing required {label} source: {path}")


def run_cmd(cmd, cwd=None):
    subprocess.run(cmd, check=True, cwd=cwd)


def atomic_build(out_path: Path, compile_fn, codesign_macos: bool = False):
    """Compile into a same-filesystem .tmp staging directory, optionally codesign, and atomically replace."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    stage_dir = Path(tempfile.mkdtemp(prefix=f".{out_path.name}.", suffix=".tmp", dir=str(out_path.parent)))
    staged = stage_dir / out_path.name
    try:
        compile_fn(staged, stage_dir)
        if not staged.is_file():
            raise RuntimeError(f"Compiler did not produce expected artifact: {staged}")
        if codesign_macos:
            run_cmd(["codesign", "--force", "--sign", "-", str(staged)])
        staged.replace(out_path)
    finally:
        shutil.rmtree(stage_dir, ignore_errors=True)
    print(f"Built {out_path}")


def has_av1_headers(inc_dirs) -> bool:
    has_svt = any((Path(d) / "svt-av1" / "EbSvtAv1Enc.h").is_file() for d in inc_dirs)
    has_dav1d = any((Path(d) / "dav1d" / "dav1d.h").is_file() for d in inc_dirs)
    return has_svt and has_dav1d


def query_compiler_sysroot(cc: str) -> str:
    try:
        out = subprocess.check_output([cc, "-print-sysroot"], stderr=subprocess.DEVNULL, text=True).strip()
        return out
    except Exception:
        return ""


def collect_unique_dirs(candidates):
    seen = set()
    dirs = []
    for raw in candidates:
        if not raw:
            continue
        p = Path(raw)
        if p.is_dir():
            s = str(p)
            if s not in seen:
                seen.add(s)
                dirs.append(s)
    return dirs


# ---------------------------------------------------------------------------
# macOS target (Apple Silicon / Darwin)
# ---------------------------------------------------------------------------
def build_macos(out_dir: Path):
    if sys.platform != "darwin":
        raise RuntimeError("Target 'macos' requires a macOS host with Xcode/xcrun toolchain")

    cc = subprocess.check_output(["xcrun", "--find", "clang"], text=True).strip()
    sdk = subprocess.check_output(["xcrun", "--sdk", "macosx", "--show-sdk-path"], text=True).strip()
    mac_inc_dirs = collect_unique_dirs(["/opt/homebrew/include", "/usr/local/include"])

    # 1. libxum_apple_media.dylib (9 Apple .m modules + 8 media frameworks; no Vision/CoreML)
    for src in APPLE_MEDIA_SRCS:
        require_file(src, "Apple Metal/VideoToolbox")

    def _build_apple(staged: Path, _stage_dir: Path):
        cmd = [
            cc, *WARN_FLAGS, "-dynamiclib", "-fobjc-arc",
            "-isysroot", sdk,
            "-install_name", "@rpath/libxum_apple_media.dylib",
            *[str(s) for s in APPLE_MEDIA_SRCS],
        ]
        for fw in APPLE_MEDIA_FRAMEWORKS:
            cmd += ["-framework", fw]
        cmd += ["-o", str(staged)]
        run_cmd(cmd)

    atomic_build(out_dir / "libxum_apple_media.dylib", _build_apple, codesign_macos=True)

    # 1b. libxum_apple_ai.dylib (ANE Vision + CoreML loaded on demand only)
    for src in APPLE_AI_SRCS:
        require_file(src, "Apple ANE Vision/CoreML")

    def _build_apple_ai(staged: Path, _stage_dir: Path):
        cmd = [
            cc, *WARN_FLAGS, "-dynamiclib", "-fobjc-arc",
            "-isysroot", sdk,
            "-install_name", "@rpath/libxum_apple_ai.dylib",
            *[str(s) for s in APPLE_AI_SRCS],
        ]
        for fw in APPLE_AI_FRAMEWORKS:
            cmd += ["-framework", fw]
        cmd += ["-o", str(staged)]
        run_cmd(cmd)

    atomic_build(out_dir / "libxum_apple_ai.dylib", _build_apple_ai, codesign_macos=True)

    # 2. libxum_av1_plugin.dylib (optional dynamic dlopen SVT-AV1 + dav1d)
    if AV1_SRC.is_file() and has_av1_headers(mac_inc_dirs):
        def _build_av1_mac(staged: Path, _stage_dir: Path):
            cmd = [
                cc, *WARN_FLAGS, "-dynamiclib",
                "-isysroot", sdk,
                "-install_name", "@rpath/libxum_av1_plugin.dylib",
                "-I", str(PORTABLE_DIR),
            ]
            for d in mac_inc_dirs:
                cmd += ["-I", d]
            cmd += [str(AV1_SRC), "-lpthread", "-o", str(staged)]
            run_cmd(cmd)

        atomic_build(out_dir / "libxum_av1_plugin.dylib", _build_av1_mac, codesign_macos=True)
    else:
        print("Skipping optional macOS AV1 plugin bridge (svt-av1/dav1d headers not found)")

    # 3. libxum_audio_bridge.dylib (AudioToolbox + SoundAnalysis + dynamic dlopen libopus)
    require_file(AUDIO_SRC, "audio bridge")
    require_file(WHISPER_SRC, "whisper audio bridge")

    def _build_audio_mac(staged: Path, _stage_dir: Path):
        cmd = [
            cc, *WARN_FLAGS, "-dynamiclib",
            "-isysroot", sdk,
            "-install_name", "@rpath/libxum_audio_bridge.dylib",
            "-I", str(PORTABLE_DIR),
        ]
        for d in mac_inc_dirs:
            cmd += ["-I", d]
        srcs = [str(AUDIO_SRC), str(WHISPER_SRC)]
        extra = []
        if SOUND_AI_SRC.is_file():
            srcs.append(str(SOUND_AI_SRC))
            extra = [
                "-fobjc-arc",
                "-framework", "Foundation",
                "-framework", "AVFoundation",
                "-framework", "CoreMedia",
                "-framework", "SoundAnalysis",
            ]
        cmd += srcs + extra + ["-framework", "AudioToolbox", "-lpthread", "-o", str(staged)]
        run_cmd(cmd)

    atomic_build(out_dir / "libxum_audio_bridge.dylib", _build_audio_mac, codesign_macos=True)

    # 4. libxum_portable_media.dylib (cross-platform portable GPU/codec/pixel bridge)
    require_file(PORTABLE_SRC, "portable media bridge")
    require_file(PORTABLE_VIDEO_SRC, "portable video codec bridge")
    require_file(PORTABLE_IMG_SRC, "portable image codec bridge")
    require_file(PORTABLE_CAPTURE_SRC, "portable capture bridge")

    def _build_portable_mac(staged: Path, _stage_dir: Path):
        cmd = [
            cc, *WARN_FLAGS, "-dynamiclib",
            "-isysroot", sdk,
            "-install_name", "@rpath/libxum_portable_media.dylib",
            "-I", str(PORTABLE_DIR),
            str(PORTABLE_SRC),
            str(PORTABLE_VIDEO_SRC),
            str(PORTABLE_IMG_SRC),
            str(PORTABLE_CAPTURE_SRC),
            "-lpthread", "-lm",
            "-o", str(staged),
        ]
        run_cmd(cmd)

    atomic_build(out_dir / "libxum_portable_media.dylib", _build_portable_mac, codesign_macos=True)

    # 5. libxum_onnx_bridge.dylib (dynamic dlopen ONNX Runtime AI bridge)
    require_file(ONNX_SRC, "ONNX AI bridge")

    def _build_onnx_mac(staged: Path, _stage_dir: Path):
        cmd = [
            cc, *WARN_FLAGS, "-dynamiclib",
            "-isysroot", sdk,
            "-install_name", "@rpath/libxum_onnx_bridge.dylib",
            "-I", str(PORTABLE_DIR),
            "-I", str(AI_DIR),
            str(ONNX_SRC),
            "-lpthread", "-lm",
            "-o", str(staged),
        ]
        run_cmd(cmd)

    atomic_build(out_dir / "libxum_onnx_bridge.dylib", _build_onnx_mac, codesign_macos=True)


# ---------------------------------------------------------------------------
# Linux target (native or CC cross-compile)
# ---------------------------------------------------------------------------
def resolve_linux_compiler() -> str:
    env_cc = os.environ.get("LINUX_CC")
    if env_cc:
        return env_cc
    if sys.platform.startswith("linux"):
        for cand in (
            os.environ.get("CC"),
            shutil.which("cc"),
            shutil.which("gcc"),
            shutil.which("clang"),
        ):
            if cand:
                return cand
        raise RuntimeError("No C compiler found for Linux target (set LINUX_CC/CC or install cc/gcc/clang)")
    for cand in (
        shutil.which("aarch64-linux-gnu-gcc"),
        "/opt/homebrew/bin/aarch64-linux-gnu-gcc",
        "/usr/local/bin/aarch64-linux-gnu-gcc",
        shutil.which("x86_64-linux-gnu-gcc"),
        os.environ.get("CC"),
    ):
        if cand and (Path(cand).is_file() or shutil.which(cand)):
            return cand
    raise RuntimeError(
        "No Linux cross-compiler found (set LINUX_CC or install aarch64-linux-gnu-gcc / x86_64-linux-gnu-gcc)"
    )


def build_linux(out_dir: Path):
    cc = resolve_linux_compiler()

    cand_inc = []
    for env_key in ("LINUX_INCLUDE_DIR", "C_INCLUDE_PATH"):
        val = os.environ.get(env_key, "")
        if val:
            cand_inc.extend(val.split(os.pathsep))
    sysroot = query_compiler_sysroot(cc)
    if sysroot:
        cand_inc.extend([
            str(Path(sysroot) / "usr" / "include"),
            str(Path(sysroot) / "include"),
        ])
    if sys.platform.startswith("linux"):
        cand_inc.extend(["/usr/include", "/usr/local/include"])
    linux_inc_dirs = collect_unique_dirs(cand_inc)

    # 1. libxum_portable_media.so
    require_file(PORTABLE_SRC, "portable media bridge")
    require_file(PORTABLE_VIDEO_SRC, "portable video codec bridge")
    require_file(PORTABLE_IMG_SRC, "portable image codec bridge")
    require_file(PORTABLE_CAPTURE_SRC, "portable capture bridge")

    def _build_portable_linux(staged: Path, _stage_dir: Path):
        cmd = [
            cc, *WARN_FLAGS, "-shared", "-fPIC",
            "-I", str(PORTABLE_DIR),
            str(PORTABLE_SRC),
            str(PORTABLE_VIDEO_SRC),
            str(PORTABLE_IMG_SRC),
            str(PORTABLE_CAPTURE_SRC),
            "-ldl", "-lpthread", "-lm",
            "-o", str(staged),
        ]
        run_cmd(cmd)

    atomic_build(out_dir / "libxum_portable_media.so", _build_portable_linux)

    # 2. libxum_onnx_bridge.so
    require_file(ONNX_SRC, "ONNX AI bridge")

    def _build_onnx_linux(staged: Path, _stage_dir: Path):
        cmd = [
            cc, *WARN_FLAGS, "-shared", "-fPIC",
            "-I", str(PORTABLE_DIR),
            "-I", str(AI_DIR),
            str(ONNX_SRC),
            "-ldl", "-lpthread", "-lm",
            "-o", str(staged),
        ]
        run_cmd(cmd)

    atomic_build(out_dir / "libxum_onnx_bridge.so", _build_onnx_linux)

    # 3. libxum_audio_bridge.so
    require_file(AUDIO_SRC, "audio bridge")
    require_file(WHISPER_SRC, "whisper audio bridge")

    def _build_audio_linux(staged: Path, _stage_dir: Path):
        cmd = [
            cc, *WARN_FLAGS, "-shared", "-fPIC",
            "-I", str(PORTABLE_DIR),
        ]
        for d in linux_inc_dirs:
            if d != "/usr/include":
                cmd += ["-I", d]
        cmd += [str(AUDIO_SRC), str(WHISPER_SRC), "-ldl", "-lpthread", "-lm", "-o", str(staged)]
        run_cmd(cmd)

    atomic_build(out_dir / "libxum_audio_bridge.so", _build_audio_linux)

    # 4. libxum_av1_plugin.so (optional, only if svt-av1 & dav1d headers found)
    if AV1_SRC.is_file() and has_av1_headers(linux_inc_dirs):
        def _build_av1_linux(staged: Path, _stage_dir: Path):
            cmd = [
                cc, *WARN_FLAGS, "-shared", "-fPIC",
                "-I", str(PORTABLE_DIR),
            ]
            for d in linux_inc_dirs:
                if d != "/usr/include":
                    cmd += ["-I", d]
            cmd += [str(AV1_SRC), "-ldl", "-lpthread", "-o", str(staged)]
            run_cmd(cmd)

        atomic_build(out_dir / "libxum_av1_plugin.so", _build_av1_linux)
    else:
        print("Skipping optional Linux AV1 plugin bridge (svt-av1/dav1d headers not found)")


# ---------------------------------------------------------------------------
# Windows target (native MSVC/MinGW/Clang or MinGW-w64 cross-compile)
# ---------------------------------------------------------------------------
def resolve_windows_compiler() -> str:
    env_cc = os.environ.get("WIN_CC")
    if env_cc:
        return env_cc
    if sys.platform in ("win32", "cygwin", "msys"):
        for cand in (os.environ.get("CC"), shutil.which("gcc"), shutil.which("clang"), shutil.which("cl")):
            if cand:
                return cand
        raise RuntimeError("No Windows C compiler found (set WIN_CC or install gcc/clang/cl)")
    for cand in (
        shutil.which("x86_64-w64-mingw32-gcc"),
        "/opt/homebrew/bin/x86_64-w64-mingw32-gcc",
        "/usr/local/bin/x86_64-w64-mingw32-gcc",
        shutil.which("x86_64-w64-mingw32-clang"),
    ):
        if cand and Path(cand).is_file():
            return cand
    raise RuntimeError(
        "No Windows cross-compiler found (set WIN_CC or install x86_64-w64-mingw32-gcc)"
    )


def build_windows(out_dir: Path):
    cc = resolve_windows_compiler()
    cc_name = Path(cc).name.lower()
    is_msvc = Path(cc).stem.lower() == "cl"
    is_mingw_gcc = (not is_msvc) and ("mingw" in cc_name or "gcc" in cc_name)

    cand_inc = []
    win_inc_env = os.environ.get("WIN_INCLUDE_DIR", "")
    if win_inc_env:
        cand_inc.extend(win_inc_env.split(os.pathsep))
    if not is_msvc:
        sysroot = query_compiler_sysroot(cc)
        if sysroot:
            sr = Path(sysroot)
            cand_inc.extend([
                str(sr / "x86_64-w64-mingw32" / "include"),
                str(sr / "include"),
                str(sr / "mingw" / "include"),
            ])
    if sys.platform in ("win32", "cygwin", "msys"):
        cand_inc.extend(["/mingw64/include", "C:/msys64/mingw64/include"])
    win_inc_dirs = collect_unique_dirs(cand_inc)

    def _compile_win_dll(src, out_name: str, extra_incs=None, extra_libs=None):
        extra_incs = extra_incs or []
        extra_libs = extra_libs or []
        src_list = [str(s) for s in src] if isinstance(src, (list, tuple)) else [str(src)]

        def _build(staged: Path, stage_dir: Path):
            if is_msvc:
                cmd = [cc, "/nologo", "/O2", "/W3", "/LD", f"/I{PORTABLE_DIR}"]
                for inc in extra_incs:
                    cmd.append(f"/I{inc}")
                cmd += [*src_list, f"/Fe:{staged}"]
                run_cmd(cmd, cwd=str(stage_dir))
            else:
                cmd = [cc, *WARN_FLAGS, "-shared", "-I", str(PORTABLE_DIR)]
                for inc in extra_incs:
                    cmd += ["-I", str(inc)]
                if is_mingw_gcc:
                    cmd.append("-static-libgcc")
                cmd.extend(src_list)
                cmd.extend(extra_libs)
                cmd += ["-o", str(staged)]
                run_cmd(cmd)

        atomic_build(out_dir / out_name, _build)

    # 1. xum_portable_media.dll
    require_file(PORTABLE_SRC, "portable media bridge")
    require_file(PORTABLE_VIDEO_SRC, "portable video codec bridge")
    require_file(PORTABLE_IMG_SRC, "portable image codec bridge")
    require_file(PORTABLE_CAPTURE_SRC, "portable capture bridge")
    _compile_win_dll([PORTABLE_SRC, PORTABLE_VIDEO_SRC, PORTABLE_IMG_SRC, PORTABLE_CAPTURE_SRC], "xum_portable_media.dll", extra_libs=["-lgdi32", "-luser32", "-lwinmm", "-lm"])

    # 2. xum_onnx_bridge.dll
    require_file(ONNX_SRC, "ONNX AI bridge")
    _compile_win_dll(ONNX_SRC, "xum_onnx_bridge.dll", extra_incs=[AI_DIR], extra_libs=["-lm"])

    # 3. xum_audio_bridge.dll
    require_file(AUDIO_SRC, "audio bridge")
    require_file(WHISPER_SRC, "whisper audio bridge")
    _compile_win_dll([AUDIO_SRC, WHISPER_SRC], "xum_audio_bridge.dll", extra_libs=["-lm"])

    # 4. xum_av1_plugin.dll (optional, only if svt-av1 & dav1d headers found for Windows target)
    if AV1_SRC.is_file() and has_av1_headers(win_inc_dirs):
        _compile_win_dll(AV1_SRC, "xum_av1_plugin.dll", extra_incs=win_inc_dirs)
    else:
        print("Skipping optional Windows AV1 plugin bridge (svt-av1/dav1d headers not found for Windows target)")


def resolve_host_target() -> str:
    if sys.platform == "darwin":
        return "macos"
    if sys.platform.startswith("linux"):
        return "linux"
    if sys.platform in ("win32", "cygwin", "msys"):
        return "windows"
    raise RuntimeError(f"Unsupported host platform: {sys.platform}")


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Build xum native bridges for macOS, Linux, or Windows.")
    parser.add_argument(
        "--target",
        choices=("host", "macos", "linux", "windows"),
        default="host",
        help="Target OS to build native bridges for (default: host)",
    )
    parser.add_argument(
        "--out-dir",
        default=str(HERE),
        help="Output directory for compiled shared libraries (default: native/)",
    )
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv if argv is not None else sys.argv[1:])
    try:
        target = resolve_host_target() if args.target == "host" else args.target
        out_dir = Path(args.out_dir).resolve()
        if target == "macos":
            build_macos(out_dir)
        elif target == "linux":
            build_linux(out_dir)
        elif target == "windows":
            build_windows(out_dir)
        else:
            raise RuntimeError(f"Unknown build target: {target}")
        return 0
    except subprocess.CalledProcessError as exc:
        print(f"ERROR: native build command failed with exit code {exc.returncode}: {exc.cmd}", file=sys.stderr)
        return exc.returncode or 1
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
