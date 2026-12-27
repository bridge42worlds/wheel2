"""Run the 12-board firmware replay without serial ports, Wi-Fi or hardware.

    python tools/test_bmi_dual.py
    python tools/test_bmi_dual.py --stress   # add two 2% packet-loss runs
    python tools/test_bmi_dual.py --mixed --stress  # 12 mixed runs incl. extra loss seeds

Uses the project-local Zig installation, a system C++17 compiler, or CXX.
"""
import argparse
import os
from pathlib import Path
import shutil
import subprocess


ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
EXE = ".exe" if os.name == "nt" else ""


def compiler():
    if os.environ.get("CXX"):
        return [os.environ["CXX"]]
    zig = BUILD / "host-tools" / "ziglang" / ("zig" + EXE)
    if zig.is_file():
        return [str(zig), "c++"]
    for name in ("c++", "clang++", "g++"):
        if shutil.which(name):
            return [name]
    return ["zig", "c++"]


def replay(stress=False, mixed=False):
    BUILD.mkdir(exist_ok=True)
    if mixed:
        for module in ("config", "dual", "driver"):
            out = BUILD / ("mpu_dual_" + module + EXE)
            flags = ["-pthread"] if os.name != "nt" else []
            subprocess.run([*compiler(), "-std=c++17", "-O2", "-UNDEBUG", *flags,
                            f"tools/mpu24_host/{module}.cpp", "-o", str(out)], cwd=ROOT, check=True)
            subprocess.run([str(out)], cwd=ROOT, timeout=60, check=True)
    for test in ("test_bmi_defer", "test_bmi_dual_sync", "test_bmi_dual_table",
                 "test_bmi_dual_capture", "test_bmi_dual"):
        # Select the MPU coordinator deadlines, table capacity and pacing.
        # The BMI capture regression keeps the original image.
        mixed_run = mixed and test == "test_bmi_dual"
        mpu = mixed and test in ("test_bmi_dual", "test_bmi_dual_sync", "test_bmi_dual_table")
        name = test.replace("bmi_dual", "bmi_mixed") if mpu else test
        out = BUILD / (name + EXE)
        flags = ["-pthread"] if os.name != "nt" else []
        if mpu:
            flags.append("-DMPU_DUAL")
        subprocess.run([*compiler(), "-std=c++17", "-O2", "-UNDEBUG", *flags,
                        f"tools/{test}.cpp", "-o", str(out)], cwd=ROOT, check=True)
        extra = ["--stress"] if stress and test == "test_bmi_dual" else []
        if mixed_run:
            extra.append("--mixed")
        subprocess.run([str(out), *extra], cwd=ROOT, timeout=300 if mixed_run else 180, check=True)
        if mixed_run and stress:
            subprocess.run([str(out), "--mixed", "--sensitivity"], cwd=ROOT, timeout=300, check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stress", action="store_true",
                        help="also run both batches at 2%% packet loss (both RPM orders for --mixed)")
    parser.add_argument("--mixed", action="store_true", help="use 8 kHz MPU6500 FIFO records on wheel two")
    args = parser.parse_args()
    replay(args.stress, args.mixed)
