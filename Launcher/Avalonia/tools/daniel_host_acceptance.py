#!/usr/bin/env python3
"""Run the *actual* AMDNR-Linux Daniel 0.6 host pipeline under Proton.

Build original upstream tests for the ROCm-detected GPU rather than upstream's
hardcoded gfx1201. Everything runs in a newly created workspace and disposable
Proton prefix; the user's existing game, installation and Steam prefix are not
changed. A pass requires the upstream baseline AND Daniel host pipeline plus
finite, materially different output, not merely a HIP initialization.
"""
from __future__ import annotations

import argparse
from array import array
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import community_bridge as bridge
from tools.hip_gpu_arch import select_local_gpu

# Verified upstream linux-v0.3.7 build-tests.sh: two offload targets. Test
# compilation is patched ONLY in a new private workspace, never in the
# checksum-pinned extracted source or the staged game installation.
_OFFLOAD = "--offload-arch=gfx1201"
_LMXXF_SWITCH = 'args.lmxxf = all((package / name).is_file() for name in LMXXF_FILES)'
_REQUIRED = ("hip_smoke.log", "hip_registration.log", "d3d12_interop.log",
             "host_shaders.log", "host-pipeline-baseline.log",
             "host-pipeline-daniel.log")
_DANIEL = ("dlssnr_amd_pass1.dll", "dlssnr_amd_pass2.dll",
           "dlssnr_amd_pass3.dll", "dlssnr_on_amd_weights.bin")

# Headers are published beside linux/ in the original upstream tree.
# The build's quoted ../../main/... includes resolve from linux/tests/.
_UPSTREAM_HEADERS = (
    "main/AMDNR-source/optiscaler/dlssnr/lmxxf/runtime/LmxxfNrApi.h",
    "main/AMDNR-source/optiscaler/dlssnr/amd/TemporalStability.h",
)
# These upstream test guests also hardcode gfx1201 when selecting the
# physical HIP device. Compiling a gfx1030 code object alone is insufficient.
_TARGETED_TESTS = (
    "hip_smoke.c", "hip_registration.c", "exception_context.c",
    "d3d12_interop.cpp",
)


def stage_test_sources(source: Path, destination: Path, script: str,
                       suite_source: str, gpu_arch: str) -> Path:
    """Stage only original headers/tests, changing hardcoded GPU selectors in a copy."""
    if destination.exists():
        raise ValueError("Acceptance test staging directory already exists.")
    destination.mkdir(parents=True)
    linux = destination / "linux"
    shutil.copytree(source / "linux/tests", linux / "tests", symlinks=False)
    for name in _UPSTREAM_HEADERS:
        original = source / name
        if not original.is_file() or original.is_symlink():
            raise ValueError("Reviewed upstream test header is missing: " + name)
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(original, target)

    if script.count(_OFFLOAD) != 2 or script.count("registered.hip") != 2:
        raise ValueError("Unexpected upstream test compiler targets; review required.")
    (linux / "build-tests.sh").write_text(
        script.replace(_OFFLOAD, "--offload-arch=" + gpu_arch), encoding="utf-8")
    if suite_source.count(_LMXXF_SWITCH) != 1:
        raise ValueError("Unexpected upstream lmxxf test selection; review required.")
    (linux / "test.py").write_text(
        suite_source.replace(_LMXXF_SWITCH, "args.lmxxf = False"),
        encoding="utf-8")
    for filename in _TARGETED_TESTS:
        path = linux / "tests" / filename
        source_text = path.read_text(encoding="utf-8")
        if source_text.count('"gfx1201"') != 1:
            raise ValueError("Unexpected GPU selector in upstream " + filename)
        path.write_text(
            source_text.replace('"gfx1201"', '"' + gpu_arch + '"')
                       .replace("requires gfx1201", "requires " + gpu_arch),
            encoding="utf-8")
    return linux


def output_change(baseline: Path, candidate: Path) -> dict:
    """Compare real finite float32 host outputs; reject fake/empty evidence."""
    before, after = array("f"), array("f")
    for path, dest in ((baseline, before), (candidate, after)):
        if not path.is_file() or path.is_symlink() or path.stat().st_size > 64 * 1024 * 1024:
            raise ValueError("Host frame output missing, unsafe or oversized.")
        data = path.read_bytes()
        if not data or len(data) % 4:
            raise ValueError("Host output is not nonempty float32 data.")
        dest.frombytes(data)
    if len(before) != len(after):
        raise ValueError("Host baseline and Daniel output sizes differ.")
    if not all(math.isfinite(x) for x in before) or not all(math.isfinite(x) for x in after):
        raise ValueError("Host output contains non-finite pixels.")
    differences = [abs(a - b) for a, b in zip(before, after)]
    mean = sum(differences) / len(differences)
    fraction = sum(delta > 0.001 for delta in differences) / len(differences)
    return {"mean_absolute_change": mean, "changed_fraction": fraction,
            "material_change": mean >= 0.0001 and fraction >= 0.01}


def validate_report(work: Path) -> dict:
    file = work / "results.json"
    if not file.is_file() or file.is_symlink() or file.stat().st_size > 1024 * 1024:
        raise ValueError("Fresh upstream validation results.json is missing or unsafe.")
    report = json.loads(file.read_text(encoding="utf-8"))
    if report.get("status") not in ("passed", "passed_with_skips"):
        raise ValueError("Upstream hardware/host suite did not pass.")
    tests = report.get("tests")
    if not isinstance(tests, list):
        raise ValueError("Upstream suite has no test results.")
    for name in _REQUIRED:
        matching = [t for t in tests if isinstance(t, dict) and t.get("log") == name]
        if len(matching) != 1 or matching[0].get("status") != "passed" or matching[0].get("exit_code") != 0:
            raise ValueError("Required GPU/host pipeline test missing, skipped or failed: " + name)
        log = work / name
        if not log.is_file() or log.is_symlink() or "PASS:" not in log.read_text(
                encoding="utf-8", errors="replace")[-4096:]:
            raise ValueError("No matching GPU/host PASS evidence for " + name)
    change = output_change(work / "host-baseline.bin", work / "host-daniel.bin")
    if not change["material_change"]:
        raise ValueError("Daniel output is not materially different from NR-off.")
    return {"passed": True, "scope": "real_upstream_daniel_host_pipeline",
            "verified_tests": list(_REQUIRED), **change,
            "neuralhub_09_verified": False, "gameplay_verified": False}


def acceptance(proton: Path, *, runtime: str = "0.6.0",
               host: str = bridge.DEFAULT_HOST_VERSION,
               output_root: Path | None = None, timeout: int = 3600) -> dict:
    # Validate *before* allocating the output workspace or running any process.
    host, runtime = bridge.validate_pair(host, runtime)
    if runtime == "lmxxf":
        raise ValueError("Select an actual Daniel pass-DLL runtime.")
    package = bridge.prepared_path(runtime, host)
    if not bridge.package_is_ready(package, runtime, host):
        raise ValueError(
            "No verified Daniel package. Use --bridge-prepare with --bridge-runtime "
            + runtime + " and your owned d3dcompiler_47.dll first.")
    if not all((package / name).is_file() and not (package / name).is_symlink()
               for name in _DANIEL):
        raise ValueError("Verified package lacks the Daniel three-pass DLLs or weights.")
    source = bridge.source_path()
    manifest = source / "RELEASE-MANIFEST.json"
    original = source / "linux/build-tests.sh"
    suite = source / "linux/test.py"
    inputs = source / "linux/tests"
    if not all(p.is_file() and not p.is_symlink() for p in (manifest, original, suite)) or not inputs.is_dir():
        raise ValueError("Pinned AMDNR-Linux test sources are not prepared.")
    if json.loads(manifest.read_text(encoding="utf-8")).get("release") != "linux-v" + bridge.VERSION:
        raise ValueError("Test source has an unexpected release identity.")
    script = original.read_text(encoding="utf-8")
    suite_source = suite.read_text(encoding="utf-8")
    if timeout < 300 or timeout > 7200:
        raise ValueError("Acceptance timeout must be 300-7200 seconds.")
    proton = Path(proton).expanduser().resolve(strict=True)
    if proton.name == "proton" and proton.is_file():
        proton = proton.parent
    if not ((proton / "proton").is_file() and
            os.access(proton / "proton", os.X_OK) and
            (proton / "files/bin/wine").is_file()):
        raise ValueError("Select a complete Proton installation directory or its proton script.")
    gpu = select_local_gpu()
    if gpu["arch"] not in ("gfx1030", "gfx1031", "gfx1032", "gfx1034", "gfx1035", "gfx1036"):
        # This is deliberately the FIRST hardware acceptance for the user's
        # RDNA2 Daniel 0.6 path, not a claim about all GPUs.
        raise ValueError("This Daniel hardware acceptance is currently scoped to RDNA2 GPUs.")
    root = Path(output_root).expanduser() if output_root is not None else bridge.cache_dir() / "acceptance-runs"
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="stage-", dir=root) as staging:
        build_source = stage_test_sources(
            source, Path(staging) / "sources", script, suite_source, gpu["arch"])
        private_suite = build_source / "test.py"
        work = Path(tempfile.mkdtemp(prefix="daniel-" + runtime + "-", dir=root))
        build = work / "build"
        env = os.environ.copy()
        env["AMDNR_BUILD_DIR"] = str(build)
        try:
            built = subprocess.run(["bash", str(build_source / "build-tests.sh")],
                                   cwd=build_source, env=env, text=True,
                                   capture_output=True, timeout=min(timeout, 1800), check=False)
            if built.returncode:
                raise ValueError("Real upstream GPU test compilation failed: " +
                                 (built.stdout + "\n" + built.stderr)[-3000:])
            env["PYTHONPATH"] = str(source / "linux") + (
                os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
            cmd = [sys.executable, str(private_suite), "--proton", str(proton),
                   "--package", str(package), "--build", str(build),
                   "--output", str(work), "--frames", "720", "--host-pipeline",
                   "--daniel-runtime", str(package)]
            finished = subprocess.run(cmd, cwd=source, env=env, text=True,
                                      capture_output=True, timeout=timeout, check=False)
            if finished.returncode:
                raise ValueError("Upstream host pipeline failed: " +
                                 (finished.stdout + "\n" + finished.stderr)[-3000:])
            result = validate_report(work)
            return {**result, "runtime": runtime, "host": host,
                    "gpu_arch": gpu["arch"], "gpu_pci": gpu["pci"],
                    "evidence_directory": str(work), "game_files_modified": False,
                    "temporary_prefix": True}
        except (ValueError, OSError, subprocess.TimeoutExpired) as error:
            raise ValueError(str(error) + "\nAcceptance artifacts: " + str(work)) from error


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--proton", type=Path, required=True,
                        help="Existing Proton installation directory, or executable proton script")
    parser.add_argument("--runtime", default="0.6.0",
                        choices=("0.6.0", "0.5.1", "0.5.0", "0.4.3", "0.4.1", "0.4.0"))
    parser.add_argument("--host", default=bridge.DEFAULT_HOST_VERSION)
    parser.add_argument("--output-root", type=Path)
    args = parser.parse_args()
    try:
        result = acceptance(args.proton, runtime=args.runtime, host=args.host,
                            output_root=args.output_root)
    except (ValueError, OSError) as exc:
        print(json.dumps({"passed": False, "error": str(exc)}))
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
