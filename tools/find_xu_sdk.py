#!/usr/bin/env python3
"""Discover and verify the Xu SDK toolchain pinned in xu.xun."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
XU_XUN = ROOT / "xu.xun"
VER_RE = re.compile(r"Xu Compiler Toolchain v([^\s]+)")


def read_pinned_xu_version() -> str:
    text = XU_XUN.read_text(encoding="utf-8")
    m = re.search(r"^xu:\s*!ver\s+([^\s]+)$", text, re.MULTILINE)
    if not m:
        raise SystemExit(f"Unable to locate `xu: !ver ...` in {XU_XUN}")
    return m.group(1)


def compiler_binary_name() -> str:
    return "xu.exe" if platform.system() == "Windows" else "xu"


def inspect_sdk(root: Path) -> tuple[bool, str, Path, Path]:
    compiler = root / "bin" / compiler_binary_name()
    stdlib = root / "src"
    if not compiler.is_file() or not stdlib.is_dir():
        return False, "", compiler, stdlib
    try:
        res = subprocess.run(
            [str(compiler), "--version"],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except OSError:
        return False, "", compiler, stdlib
    out = (res.stdout or "") + (res.stderr or "")
    m = VER_RE.search(out)
    actual = m.group(1) if m else ""
    return res.returncode == 0 and bool(actual), actual, compiler, stdlib


def candidate_roots() -> list[Path]:
    candidates: list[Path] = []
    xu_root_env = os.environ.get("XU_ROOT", "").strip()
    if xu_root_env:
        candidates.append(Path(xu_root_env).expanduser())
    candidates.extend([
        ROOT.parent / "xu",
        Path.home() / ".xu",
    ])
    which_xu = shutil.which(compiler_binary_name()) or shutil.which("xu")
    if which_xu:
        p = Path(which_xu).resolve()
        if p.parent.name == "bin":
            candidates.append(p.parent.parent)
    seen: set[Path] = set()
    unique: list[Path] = []
    for c in candidates:
        rc = c.resolve() if c.exists() else c
        if rc not in seen:
            seen.add(rc)
            unique.append(rc)
    return unique


def print_root(fallback: bool) -> int:
    val = os.environ.get("XU_DEV_ROOT", "").strip()
    if val:
        print(Path(val).expanduser())
        return 0

    pinned = read_pinned_xu_version()
    checked: list[str] = []
    for cand in candidate_roots():
        ok, actual, compiler, stdlib = inspect_sdk(cand)
        if ok and actual == pinned:
            print(cand)
            return 0
        status = f"version={actual}" if ok else (
            "missing bin/xu or src/" if not (compiler.is_file() and stdlib.is_dir()) else "version check failed"
        )
        checked.append(f"  - {cand} ({status})")

    if fallback:
        print(ROOT.parent / "xu")
        return 0

    print(
        f"ERROR: could not find Xu SDK v{pinned} (pinned in xu.xun). Checked:\n"
        + "\n".join(checked)
        + "\nHint: set XU_DEV_ROOT=<path-to-xu-sdk> or run `python3 tools/install_xu_sdk.py --dest <dir>`.",
        file=sys.stderr,
    )
    return 1


def verify_root(path_arg: str) -> int:
    pinned = read_pinned_xu_version()
    root = Path(path_arg).expanduser()
    ok, actual, compiler, stdlib = inspect_sdk(root)
    if not compiler.is_file() or not stdlib.is_dir():
        print(
            f"ERROR: invalid Xu SDK root `{root}` (expected Xu v{pinned} from xu.xun).\n"
            f"  compiler: {compiler} ({'found' if compiler.is_file() else 'MISSING'})\n"
            f"  stdlib  : {stdlib} ({'found' if stdlib.is_dir() else 'MISSING'})\n"
            "Hint: set XU_DEV_ROOT=<path-to-xu-sdk> or run `python3 tools/install_xu_sdk.py --dest <dir>`.",
            file=sys.stderr,
        )
        return 1

    allow_mismatch = os.environ.get("XU_ALLOW_VERSION_MISMATCH", "") == "1"
    if not ok or (actual != pinned and not allow_mismatch):
        print(
            f"ERROR: Xu SDK version mismatch at `{root}`.\n"
            f"  expected (xu.xun): {pinned}\n"
            f"  actual   (xu)    : {actual or 'unknown'}\n"
            f"  compiler         : {compiler}\n"
            f"  stdlib           : {stdlib}\n"
            "Hint: point XU_DEV_ROOT to Xu v"
            + pinned
            + ", run `python3 tools/install_xu_sdk.py --dest <dir>`, or set XU_ALLOW_VERSION_MISMATCH=1 to override.",
            file=sys.stderr,
        )
        return 1

    print(f"Xu SDK OK: version={actual} compiler={compiler} stdlib={stdlib}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--print-root", action="store_true", help="Print discovered Xu SDK root")
    parser.add_argument("--fallback", action="store_true", help="Fallback to sibling ../xu instead of failing in --print-root")
    parser.add_argument("--verify", metavar="PATH", help="Verify Xu SDK root against pinned version in xu.xun")
    args = parser.parse_args()

    if args.verify is not None:
        return verify_root(args.verify)
    if args.print_root:
        return print_root(args.fallback)
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
