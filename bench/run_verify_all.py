#!/usr/bin/env python3
"""Master Cross-Milestone Regression Runner (`make verify-all`)."""

import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SUITES = [
    "bench/run_m16_verify.py",
    "bench/run_m17_verify.py",
    "bench/run_m18_verify.py",
    "bench/run_m19_verify.py",
    "bench/run_m20_verify.py",
    "bench/run_m21_verify.py",
    "bench/run_m22_verify.py",
    "bench/run_m23_verify.py",
    "bench/run_m24_verify.py",
    "bench/run_m25_verify.py",
    "bench/run_m26_verify.py",
    "bench/run_m27_verify.py",
    "bench/run_m28_verify.py",
    "bench/run_m29_verify.py",
    "bench/run_m30_verify.py",
    "bench/run_m31_verify.py",
    "bench/run_m32_verify.py",
    "bench/run_m33_verify.py",
    "bench/run_m34_verify.py",
    "bench/run_m35_verify.py",
    "bench/run_m36_verify.py",
    "bench/run_m37_verify.py",
    "bench/run_m38_verify.py",
    "bench/run_m39_verify.py",
    "bench/run_m40_verify.py",
    "bench/run_m41_verify.py",
    "bench/run_m42_verify.py",
    "bench/run_m43_verify.py",
    "bench/run_m44_verify.py",
    "bench/run_m45_verify.py",
    "bench/run_m46_verify.py",
    "bench/run_m47_verify.py",
    "bench/run_compat_verify.py",
    "bench/run_agent_verify.py",
]


def build_env():
    env = os.environ.copy()
    cur_path = env.get("PATH", "")
    parts = [p for p in cur_path.split(os.pathsep) if p]
    for extra in ("/opt/homebrew/bin", "/usr/local/bin"):
        if os.path.isdir(extra) and extra not in parts:
            parts.insert(0, extra)
    env["PATH"] = os.pathsep.join(parts)
    return env


def main():
    t0 = time.perf_counter()
    env = build_env()
    print(f"=== xum Master Regression Runner ({len(SUITES)} milestone suites) ===")
    for rel in SUITES:
        path = os.path.join(ROOT, rel)
        ts = time.perf_counter()
        p = subprocess.run(
            [sys.executable, path],
            cwd=ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        dt = time.perf_counter() - ts
        if p.returncode != 0:
            print(f"[FAIL] {rel} ({dt:.2f}s)\n{p.stdout}\n{p.stderr}")
            sys.exit(1)
        print(f"[PASS] {rel} ({dt:.2f}s)")
    print(f"=== ALL {len(SUITES)}/{len(SUITES)} SUITES PASSED in {time.perf_counter() - t0:.2f}s! ===")


if __name__ == "__main__":
    main()
