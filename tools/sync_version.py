#!/usr/bin/env python3
"""Check or synchronize xum version metadata across xu.xun and cli/fmt/mod.xu."""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
XU_XUN = ROOT / "xu.xun"
FMT_MOD = ROOT / "cli" / "fmt" / "mod.xu"

SEMVER_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9.-]+)?$")


def read_xu_xun() -> tuple[str, str]:
    text = XU_XUN.read_text(encoding="utf-8")
    vm = re.search(r"^version:\s*!ver\s+([^\s]+)$", text, re.MULTILINE)
    xm = re.search(r"^xu:\s*!ver\s+([^\s]+)$", text, re.MULTILINE)
    if not vm:
        raise SystemExit(f"Missing `version: !ver ...` in {XU_XUN}")
    if not xm:
        raise SystemExit(f"Missing `xu: !ver ...` in {XU_XUN}")
    return vm.group(1), xm.group(1)


def read_fmt_version() -> str:
    text = FMT_MOD.read_text(encoding="utf-8")
    m = re.search(r'^pub const XUM_VERSION = "([^"]+)"$', text, re.MULTILINE)
    if not m:
        raise SystemExit(f"Missing `pub const XUM_VERSION = ...` in {FMT_MOD}")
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

    fmt_text = FMT_MOD.read_text(encoding="utf-8")
    fmt_new, n2 = re.subn(
        r'^(pub const XUM_VERSION = ")([^"]+)(")$',
        rf"\g<1>{new_ver}\g<3>",
        fmt_text,
        count=1,
        flags=re.MULTILINE,
    )
    if n2 != 1:
        raise SystemExit(f"Failed to update XUM_VERSION in {FMT_MOD}")
    FMT_MOD.write_text(fmt_new, encoding="utf-8")
    print(f"Updated xum version to {new_ver} in xu.xun and cli/fmt/mod.xu")


def check_version(expected_tag: str | None = None) -> int:
    xun_ver, xu_ver = read_xu_xun()
    fmt_ver = read_fmt_version()
    ok = True
    if not SEMVER_RE.fullmatch(xun_ver):
        print(f"ERROR: invalid version in xu.xun: {xun_ver}", file=sys.stderr)
        ok = False
    if xun_ver != fmt_ver:
        print(
            f"ERROR: version mismatch: xu.xun={xun_ver} vs cli/fmt/mod.xu={fmt_ver}",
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
    parser.add_argument("--set", dest="set_ver", help="Update version in xu.xun and cli/fmt/mod.xu")
    args = parser.parse_args()

    if args.set_ver:
        set_version(args.set_ver.lstrip("v"))
        return check_version(args.tag)
    return check_version(args.tag)


if __name__ == "__main__":
    raise SystemExit(main())
