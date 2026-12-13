#!/usr/bin/env python3
"""Check or synchronize xum version metadata across xu.xun, core/version/mod.xu, and cli/fmt/mod.xu."""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
XU_XUN = ROOT / "xu.xun"
CORE_VER_MOD = ROOT / "core" / "version" / "mod.xu"
FMT_MOD = ROOT / "cli" / "fmt" / "mod.xu"
LITERAL_SCAN_FILES = [
    ROOT / "format" / "mkv" / "mux.xu",
    ROOT / "cli" / "compat" / "ffprobe.xu",
]

SEMVER_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9.-]+)?$")
HARDCODED_VER_RE = re.compile(r'"[^"]*xum\s+[0-9]+\.[0-9]+\.[0-9]+')


def read_xu_xun() -> tuple[str, str]:
    text = XU_XUN.read_text(encoding="utf-8")
    vm = re.search(r"^version:\s*!ver\s+([^\s]+)$", text, re.MULTILINE)
    xm = re.search(r"^xu:\s*!ver\s+([^\s]+)$", text, re.MULTILINE)
    if not vm:
        raise SystemExit(f"Missing `version: !ver ...` in {XU_XUN}")
    if not xm:
        raise SystemExit(f"Missing `xu: !ver ...` in {XU_XUN}")
    return vm.group(1), xm.group(1)


def read_const_version(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    m = re.search(r'^pub const XUM_VERSION = "([^"]+)"$', text, re.MULTILINE)
    if not m:
        raise SystemExit(f"Missing `pub const XUM_VERSION = ...` in {path}")
    return m.group(1)


def set_version(new_ver: str) -> None:
    if not SEMVER_RE.fullmatch(new_ver):
        raise SystemExit(f"Invalid SemVer string: {new_ver}")
    xun_text = XU_XUN.read_text(encoding="utf-8")
    xun_new, n1 = re.subn(
        r"^(version:\s*!ver\s+)([^\s]+)$",
        rf"\g<1>{new_ver}",
        xun_text,
        count=1,
        flags=re.MULTILINE,
    )
    if n1 != 1:
        raise SystemExit(f"Failed to update version in {XU_XUN}")
    XU_XUN.write_text(xun_new, encoding="utf-8")

    for mod_path in (CORE_VER_MOD, FMT_MOD):
        mod_text = mod_path.read_text(encoding="utf-8")
        mod_new, n = re.subn(
            r'^(pub const XUM_VERSION = ")([^"]+)(")$',
            rf"\g<1>{new_ver}\g<3>",
            mod_text,
            count=1,
            flags=re.MULTILINE,
        )
        if n != 1:
            raise SystemExit(f"Failed to update XUM_VERSION in {mod_path}")
        mod_path.write_text(mod_new, encoding="utf-8")

    print(f"Updated xum version to {new_ver} in xu.xun, core/version/mod.xu, and cli/fmt/mod.xu")


def check_version(expected_tag: str | None = None) -> int:
    xun_ver, xu_ver = read_xu_xun()
    core_ver = read_const_version(CORE_VER_MOD)
    fmt_ver = read_const_version(FMT_MOD)
    ok = True
    if not SEMVER_RE.fullmatch(xun_ver):
        print(f"ERROR: invalid version in xu.xun: {xun_ver}", file=sys.stderr)
        ok = False
    if xun_ver != core_ver:
        print(
            f"ERROR: version mismatch: xu.xun={xun_ver} vs core/version/mod.xu={core_ver}",
            file=sys.stderr,
        )
        ok = False
    if xun_ver != fmt_ver:
        print(
            f"ERROR: version mismatch: xu.xun={xun_ver} vs cli/fmt/mod.xu={fmt_ver}",
            file=sys.stderr,
        )
        ok = False
    for scan_path in LITERAL_SCAN_FILES:
        rel = scan_path.relative_to(ROOT)
        for lineno, line in enumerate(scan_path.read_text(encoding="utf-8").splitlines(), start=1):
            if HARDCODED_VER_RE.search(line):
                print(
                    f"ERROR: hardcoded xum version literal in {rel}:{lineno}: {line.strip()}",
                    file=sys.stderr,
                )
                ok = False
    if expected_tag:
        want = f"v{xun_ver}"
        if expected_tag != want:
            print(
                f"ERROR: release tag {expected_tag} does not match xu.xun version ({want})",
                file=sys.stderr,
            )
            ok = False
    if not ok:
        return 1
    print(f"OK: xum version={xun_ver}, xu_sdk={xu_ver}" + (f", tag={expected_tag}" if expected_tag else ""))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Verify version metadata consistency")
    parser.add_argument("--tag", help="Verify expected git release tag (e.g. v0.1.0)")
    parser.add_argument("--set", dest="set_ver", help="Update version in xu.xun, core/version/mod.xu, and cli/fmt/mod.xu")
    args = parser.parse_args()

    if args.set_ver:
        set_version(args.set_ver.lstrip("v"))
        return check_version(args.tag)
    return check_version(args.tag)


if __name__ == "__main__":
    raise SystemExit(main())
