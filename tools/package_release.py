#!/usr/bin/env python3
"""Stage, smoke-test, and assemble cross-platform xum release bundles."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]

REQUIRED_LIBS = {
    "macos": [
        "libxum_apple_media.dylib",
        "libxum_apple_ai.dylib",
        "libxum_audio_bridge.dylib",
        "libxum_portable_media.dylib",
        "libxum_onnx_bridge.dylib",
    ],
    "linux": [
        "libxum_portable_media.so",
        "libxum_onnx_bridge.so",
        "libxum_audio_bridge.so",
    ],
    "windows": [
        "xum_portable_media.dll",
        "xum_onnx_bridge.dll",
        "xum_audio_bridge.dll",
    ],
}

OPTIONAL_LIBS = {
    "macos": ["libxum_av1_plugin.dylib"],
    "linux": ["libxum_av1_plugin.so"],
    "windows": ["xum_av1_plugin.dll"],
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def os_family(target: str) -> str:
    if target.startswith("macos-"):
        return "macos"
    if target.startswith("linux-"):
        return "linux"
    if target.startswith("windows-"):
        return "windows"
    raise SystemExit(f"Unsupported target: {target}")


def verify_staged_archive(archive: Path, target: str, version: str) -> None:
    fam = os_family(target)
    exe_name = "xum.exe" if fam == "windows" else "xum"
    with tempfile.TemporaryDirectory(prefix="xum-release-verify-") as tmp:
        td = Path(tmp)
        if archive.suffix == ".zip":
            with zipfile.ZipFile(archive) as zf:
                zf.extractall(td)
        else:
            with tarfile.open(archive, "r:gz") as tf:
                tf.extractall(td, filter="data")
        roots = [p for p in td.iterdir() if p.is_dir()]
        if len(roots) != 1:
            raise SystemExit(f"Expected 1 top-level dir in {archive.name}, found {len(roots)}")
        bundle = roots[0]
        exe = bundle / exe_name
        if not exe.is_file():
            raise SystemExit(f"Missing binary in bundle: {exe}")
        if fam == "windows" and not (bundle / "xum.exe.manifest").is_file():
            raise SystemExit(f"Missing Windows UTF-8 manifest in bundle: {bundle / 'xum.exe.manifest'}")
        native_dir = bundle / "native"
        for lib in REQUIRED_LIBS[fam]:
            if not (native_dir / lib).is_file():
                raise SystemExit(f"Missing required native library in bundle: {lib}")

        # Execute from an unrelated working directory to prove exe-relative native loading works
        run_cwd = td / "outside_cwd"
        run_cwd.mkdir()

        vp = subprocess.run([str(exe), "--version"], cwd=str(run_cwd), capture_output=True, text=True, check=True)
        if f"xum {version}" not in vp.stdout:
            raise SystemExit(f"Unexpected --version output: {vp.stdout!r}")

        pp = subprocess.run([str(exe), "platform", "--test-portable"], cwd=str(run_cwd), capture_output=True, text=True, check=True)
        pj = json.loads(pp.stdout)
        if not pj.get("ok") or not pj.get("portable_available"):
            raise SystemExit(f"Portable bridge smoke test failed: {pj}")

        dp = subprocess.run([str(exe), "doctor", "--json"], cwd=str(run_cwd), capture_output=True, text=True, check=True)
        dj = json.loads(dp.stdout)
        if dj.get("version") != version or not dj.get("portable_bridge"):
            raise SystemExit(f"Doctor smoke test failed: {dj}")

        print(f"PASS: verified {archive.name} (version={version}, portable_bridge=True, mad={pj.get('roundtrip_mad')})")


def cmd_stage(args: argparse.Namespace) -> int:
    target = args.target
    fam = os_family(target)
    version = args.version.lstrip("v")
    tag = f"v{version}"
    binary = args.binary.resolve()
    native_dir = args.native_dir.resolve()
    out_dir = args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    if not binary.is_file():
        raise SystemExit(f"Missing binary: {binary}")

    bundle_name = f"xum-{tag}-{target}"
    ext = "zip" if fam == "windows" else "tar.gz"
    versioned_archive = out_dir / f"{bundle_name}.{ext}"
    latest_alias = out_dir / f"xum-{target}.{ext}"

    with tempfile.TemporaryDirectory(prefix="xum-stage-") as tmp:
        stage_root = Path(tmp) / bundle_name
        stage_native = stage_root / "native"
        stage_native.mkdir(parents=True)

        exe_name = "xum.exe" if fam == "windows" else "xum"
        dst_bin = stage_root / exe_name
        shutil.copy2(binary, dst_bin)
        win_manifest = ROOT / "scripts" / "xum.exe.manifest"
        if fam == "windows" and win_manifest.is_file():
            shutil.copy2(win_manifest, stage_root / "xum.exe.manifest")
        if fam != "windows":
            dst_bin.chmod(0o755)
        if fam == "macos" and sys.platform == "darwin":
            subprocess.run(["codesign", "--force", "--sign", "-", str(dst_bin)], check=True)

        for lib in REQUIRED_LIBS[fam]:
            src = native_dir / lib
            if not src.is_file():
                raise SystemExit(f"Missing required native bridge for {target}: {src}")
            shutil.copy2(src, stage_native / lib)
        for lib in OPTIONAL_LIBS[fam]:
            src = native_dir / lib
            if src.is_file():
                shutil.copy2(src, stage_native / lib)

        for doc in ("README.md", "LICENSE", "CHANGELOG.md"):
            p = ROOT / doc
            if p.is_file():
                shutil.copy2(p, stage_root / doc)
        cli_doc = ROOT / "docs" / "CLI.md"
        if cli_doc.is_file():
            (stage_root / "docs").mkdir(exist_ok=True)
            shutil.copy2(cli_doc, stage_root / "docs" / "CLI.md")
        bench_md = ROOT / "bench" / "reports" / "ffmpeg_comparison.md"
        if bench_md.is_file():
            shutil.copy2(bench_md, stage_root / "BENCHMARK_VS_FFMPEG.md")

        if ext == "zip":
            with zipfile.ZipFile(versioned_archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
                for p in sorted(stage_root.rglob("*")):
                    if p.is_file():
                        zf.write(p, p.relative_to(stage_root.parent))
        else:
            with tarfile.open(versioned_archive, "w:gz") as tf:
                tf.add(stage_root, arcname=bundle_name)

    shutil.copy2(versioned_archive, latest_alias)
    print(f"Staged {versioned_archive} ({versioned_archive.stat().st_size} bytes)")
    if not args.skip_smoke:
        verify_staged_archive(versioned_archive, target, version)
    return 0


def extract_changelog_section(version: str) -> str:
    cl = ROOT / "CHANGELOG.md"
    if not cl.is_file():
        return ""
    text = cl.read_text(encoding="utf-8")
    pattern = re.compile(rf"^## \[{re.escape(version)}\][^\n]*\n(.*?)(?=^## \[|\Z)", re.MULTILINE | re.DOTALL)
    m = pattern.search(text)
    return m.group(1).strip() if m else ""


def render_benchmark_excerpt(version: str) -> str:
    snap_path = ROOT / "bench" / "reports" / f"ffmpeg_bench_v{version}.json"
    if not snap_path.is_file():
        return ""
    snap = json.loads(snap_path.read_text(encoding="utf-8"))
    env = snap.get("environment", {})
    sm = snap.get("summary", {})
    gm = sm.get("geomean_speedup_vs_ffmpeg")
    if gm is None:
        return ""
    lines = [
        f"### Verified Benchmark vs `FFmpeg {env.get('ffmpeg_version', '')}` (`{env.get('cpu', '')}`, `Xu {env.get('xu_version', '')}`)",
        "",
        f"- **Pass Rate**: `{sm.get('passed', 0)}/{sm.get('total_workloads', 0)}` workloads verified (`0` decode errors via `ffprobe` & `ffmpeg -v error -f null -`)",
        f"- **Overall Efficiency vs FFmpeg (Geomean)**: **`{gm:.2f}×`** (`{sm.get('wins_vs_ffmpeg', 0)}/{sm.get('compared_vs_ffmpeg', 0)}` head-to-head workloads `>= 1.00×`, efficiency ratio = `FFmpeg wall time / xum wall time`)",
        "- Full breakdown: [`bench/reports/ffmpeg_comparison.md`](https://github.com/xulang-org/xum/blob/main/bench/reports/ffmpeg_comparison.md)",
    ]
    return "\n".join(lines)


def cmd_assemble(args: argparse.Namespace) -> int:
    version = args.version.lstrip("v")
    tag = f"v{version}"
    staged_dir = args.staged_dir.resolve()
    out_dir = args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    archives = sorted(
        p for p in staged_dir.rglob("*")
        if p.is_file() and (p.name.endswith(".tar.gz") or p.name.endswith(".zip"))
    )
    if not archives:
        raise SystemExit(f"No staged archives found under {staged_dir}")

    for src in archives:
        shutil.copy2(src, out_dir / src.name)

    install_sh = ROOT / "scripts" / "install.sh"
    if install_sh.is_file():
        dst_sh = out_dir / "install.sh"
        sh_txt = install_sh.read_text(encoding="utf-8")
        if 'DEFAULT_VERSION="latest"' not in sh_txt:
            raise SystemExit("scripts/install.sh is missing DEFAULT_VERSION=\"latest\" anchor")
        dst_sh.write_text(
            sh_txt.replace('DEFAULT_VERSION="latest"', f'DEFAULT_VERSION="{tag}"', 1),
            encoding="utf-8",
        )
        dst_sh.chmod(0o755)

    install_ps1 = ROOT / "scripts" / "install.ps1"
    if install_ps1.is_file():
        dst_ps1 = out_dir / "install.ps1"
        ps1_txt = install_ps1.read_text(encoding="utf-8")
        if "$DefaultVersion = 'latest'" not in ps1_txt:
            raise SystemExit("scripts/install.ps1 is missing $DefaultVersion = 'latest' anchor")
        dst_ps1.write_text(
            ps1_txt.replace("$DefaultVersion = 'latest'", f"$DefaultVersion = '{tag}'", 1),
            encoding="utf-8",
        )

    # Generate SHA256SUMS for all release payloads
    payload_files = sorted(
        p for p in out_dir.iterdir()
        if p.is_file() and p.name not in ("SHA256SUMS", "RELEASE_NOTES.md")
    )
    sum_lines = [f"{sha256_file(p)}  {p.name}" for p in payload_files]
    (out_dir / "SHA256SUMS").write_text("\n".join(sum_lines) + "\n", encoding="utf-8")

    # Generate RELEASE_NOTES.md
    notes: list[str] = [f"# xum {tag}", ""]
    if args.custom_notes and args.custom_notes.is_file():
        custom = args.custom_notes.read_text(encoding="utf-8").strip()
        if custom:
            notes += [custom, ""]
    cl_body = extract_changelog_section(version)
    if cl_body:
        notes += [cl_body, ""]
    bench_excerpt = render_benchmark_excerpt(version)
    if bench_excerpt:
        notes += [bench_excerpt, ""]

    notes += [
        "### Quick Install",
        "",
        "**macOS / Linux:**",
        "```sh",
        f"curl -fsSL https://github.com/xulang-org/xum/releases/download/{tag}/install.sh | XUM_VERSION={tag} sh",
        "```",
        "",
        "**Windows (PowerShell):**",
        "```powershell",
        f"$env:XUM_VERSION='{tag}'; irm https://github.com/xulang-org/xum/releases/download/{tag}/install.ps1 | iex",
        "```",
        "",
        "### Release Assets",
        "",
        "| Asset | Size | SHA-256 |",
        "| --- | ---: | --- |",
    ]
    for p in payload_files:
        sz_mib = p.stat().st_size / (1024.0 * 1024.0)
        sz_str = f"{sz_mib:.2f} MiB" if sz_mib >= 0.1 else f"{p.stat().st_size} B"
        notes.append(f"| `{p.name}` | {sz_str} | `{sha256_file(p)[:16]}…` |")
    notes.append("")
    (out_dir / "RELEASE_NOTES.md").write_text("\n".join(notes), encoding="utf-8")

    # Write validation receipt covering all files to publish
    assets_manifest: dict[str, dict[str, object]] = {}
    for p in sorted(out_dir.iterdir()):
        if p.is_file() and p.name != "RELEASE_NOTES.md":
            assets_manifest[p.name] = {
                "size": p.stat().st_size,
                "sha256": sha256_file(p),
            }
    receipt = {
        "tag": tag,
        "version": version,
        "source_commit": args.commit,
        "assets": assets_manifest,
    }
    args.receipt.parent.mkdir(parents=True, exist_ok=True)
    args.receipt.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(f"Assembled {len(assets_manifest)} release assets in {out_dir}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_stage = sub.add_parser("stage", help="Stage and smoke-test a single target archive")
    p_stage.add_argument("--target", required=True)
    p_stage.add_argument("--version", required=True)
    p_stage.add_argument("--binary", type=Path, required=True)
    p_stage.add_argument("--native-dir", type=Path, required=True)
    p_stage.add_argument("--out-dir", type=Path, required=True)
    p_stage.add_argument("--skip-smoke", action="store_true")
    p_stage.set_defaults(func=cmd_stage)

    p_asm = sub.add_parser("assemble", help="Assemble release assets, SHA256SUMS, notes, and receipt")
    p_asm.add_argument("--staged-dir", type=Path, required=True)
    p_asm.add_argument("--out-dir", type=Path, required=True)
    p_asm.add_argument("--version", required=True)
    p_asm.add_argument("--commit", required=True)
    p_asm.add_argument("--receipt", type=Path, required=True)
    p_asm.add_argument("--custom-notes", type=Path)
    p_asm.set_defaults(func=cmd_assemble)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
