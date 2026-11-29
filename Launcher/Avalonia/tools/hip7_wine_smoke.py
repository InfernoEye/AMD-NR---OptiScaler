#!/usr/bin/env python3
"""Opt-in PE-to-Unix HIP bridge smoke test in a disposable Wine prefix.

This tool does not modify Steam, a game, or an existing Wine/Proton prefix.
It tests the compiled bridge under the selected host Wine, not Proton-in-game.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import community_bridge as bridge

SMOKE_C = r"""
#include <windows.h>
#include <stdio.h>
#include <stdint.h>
#include <string.h>

typedef int (WINAPI *hip_init_t)(unsigned int);
typedef int (WINAPI *hip_count_t)(int *);
typedef int (WINAPI *hip_device_t)(int);
typedef int (WINAPI *hip_malloc_pitch_t)(void **, size_t *, size_t, size_t);
typedef int (WINAPI *hip_memset_2d_t)(void *, size_t, int, size_t, size_t);
typedef int (WINAPI *hip_memcpy_2d_t)(void *, size_t, const void *, size_t,
                                     size_t, size_t, int);
typedef int (WINAPI *hip_free_t)(void *);

#define REQUIRE(test, message) do { if (!(test)) { \
    fprintf(stderr, "FAIL: %s\n", message); return 1; } } while (0)
#define CALL_OK(call) do { int rc = (call); if (rc) { \
    fprintf(stderr, "FAIL: %s returned HIP error %d\n", #call, rc); return 1; } } while (0)

int main(void) {
    HMODULE dll = LoadLibraryA("amdhip64_7.dll");
    if (!dll) {
        fprintf(stderr, "FAIL: LoadLibraryA(amdhip64_7.dll) Windows error %lu\n",
                (unsigned long)GetLastError());
        return 1;
    }
    hip_init_t init = (hip_init_t)GetProcAddress(dll, "hipInit");
    hip_count_t get_count = (hip_count_t)GetProcAddress(dll, "hipGetDeviceCount");
    hip_device_t set_device = (hip_device_t)GetProcAddress(dll, "hipSetDevice");
    hip_malloc_pitch_t alloc = (hip_malloc_pitch_t)GetProcAddress(dll, "hipMallocPitch");
    hip_memset_2d_t clear = (hip_memset_2d_t)GetProcAddress(dll, "hipMemset2D");
    hip_memcpy_2d_t copy = (hip_memcpy_2d_t)GetProcAddress(dll, "hipMemcpy2D");
    hip_free_t release = (hip_free_t)GetProcAddress(dll, "hipFree");
    REQUIRE(init && get_count && set_device && alloc && clear && copy && release,
            "required Windows HIP exports");
    int count = 0;
    CALL_OK(init(0));
    CALL_OK(get_count(&count));
    printf("HIP devices through Wine: %d\n", count);
    REQUIRE(count > 0, "at least one HIP GPU");
    CALL_OK(set_device(0));
    void *device = NULL;
    size_t pitch = 0;
    CALL_OK(alloc(&device, &pitch, 16, 2));
    REQUIRE(device != NULL && pitch >= 16, "hipMallocPitch allocation");
    int result = clear(device, pitch, 0x5a, 16, 2);
    if (!result) {
        unsigned char bytes[32] = {0};
        result = copy(bytes, 16, device, pitch, 16, 2, 2);
        if (!result) {
            for (size_t i = 0; i < sizeof(bytes); ++i)
                if (bytes[i] != 0x5a) {
                    fprintf(stderr, "FAIL: GPU round-trip byte %zu mismatch\n", i);
                    result = -1;
                    break;
                }
        }
    }
    int free_result = release(device);
    REQUIRE(result == 0, "hipMemset2D/hipMemcpy2D GPU round-trip");
    REQUIRE(free_result == 0, "hipFree");
    /* Proton can redirect guest stdout/stderr to its own log. Record
       the actual GPU validation beside this disposable executable. */
    char marker[MAX_PATH];
    DWORD length = GetModuleFileNameA(NULL, marker, sizeof(marker));
    REQUIRE(length > 0 && length < sizeof(marker), "GetModuleFileNameA");
    char *slash = strrchr(marker, '\\\\');
    REQUIRE(slash != NULL, "test executable location");
    strcpy(slash + 1, "hip7-smoke-pass.txt");
    FILE *report = fopen(marker, "wb");
    REQUIRE(report != NULL, "open GPU validation marker");
    int wrote = fputs("PASS: Wine PE -> Unix HIP -> GPU 2D round-trip\\n", report);
    int closed = fclose(report);
    REQUIRE(wrote >= 0 && closed == 0, "write GPU validation marker");
    puts("PASS: Wine PE -> Unix HIP -> GPU 2D round-trip");
    return 0;
}
"""


def validate_package(package: Path) -> tuple[Path, Path, Path]:
    package = package.expanduser().resolve(strict=True)
    if not bridge.package_is_ready(package, "lmxxf", bridge.DEFAULT_HOST_VERSION):
        raise ValueError("Selected package is not a verified default-host lmxxf package.")
    if bridge.experimental_hip7_receipt(package) is None:
        raise ValueError("Experimental HIP7 checksum receipt is missing or incorrect.")
    bundle = package / "amdnr-linux"
    dll = bundle / "x86_64-windows/amdhip64_7.dll"
    unix = bundle / "x86_64-unix/amdhip64_7.so"
    hip = bundle / "rocm/lib/libamdhip64.so.7"
    if not all(p.is_file() and not p.is_symlink() for p in (dll, unix, hip)):
        raise ValueError("Prepared HIP bridge DLL, Unix library or private ROCm library is missing.")
    return dll, unix, hip


def smoke(package: Path, *, wine: str = "wine", compiler: str = "winegcc",
          timeout: int = 120, proton: Path | None = None) -> dict:
    dll, unix, hip = validate_package(package)
    if timeout < 10 or timeout > 600:
        raise ValueError("Timeout must be between 10 and 600 seconds.")
    if not shutil.which(compiler):
        raise ValueError("winegcc is required to compile the Windows smoke test.")
    if proton is None:
        if not shutil.which(wine):
            raise ValueError("Wine is required. Pass --wine or --proton.")
    else:
        proton = proton.expanduser().resolve(strict=True)
        if not proton.is_file() or not os.access(proton, os.X_OK) or proton.name != "proton":
            raise ValueError("Choose an executable Proton launcher script named 'proton'.")
    with tempfile.TemporaryDirectory(prefix="amdnr-hip7-wine-") as scratch:
        tmp = Path(scratch)
        source = tmp / "smoke.c"
        target = tmp / "smoke.exe"
        source.write_text(SMOKE_C, encoding="utf-8")
        build = subprocess.run([compiler, "-b", "x86_64-w64-mingw32", "-m64",
                                "-O2", str(source), "-o", str(target)],
                               cwd=tmp, capture_output=True, text=True, timeout=timeout)
        if build.returncode:
            raise ValueError("PE smoke program compilation failed: " +
                             (build.stdout + "\n" + build.stderr)[-3500:])
        if not target.is_file() or target.open("rb").read(2) != b"MZ":
            raise ValueError("Wine compiler did not generate an x64 PE executable.")
        # Windows searches beside the executable first. WINEPATH is not a
        # reliable replacement for installing a non-system application DLL.
        # Copy only to this disposable directory; never touch a game/prefix.
        shutil.copy2(dll, tmp / "amdhip64_7.dll")
        # Wine appends /x86_64-unix when resolving a paired unixlib. Point
        # WINEDLLPATH at its parent, not the x86_64-unix directory itself.
        # This is read-only and never affects an existing Wine/Proton prefix.
        env = os.environ.copy()
        env.update({
            "WINEPREFIX": str(tmp / "prefix"),
            "WINEARCH": "win64",
            "WINEDLLPATH": str(unix.parent.parent),
            # This PE was marked Wine builtin by winebuild --builtin; the
            # unixcall gate requires Wine to load it as builtin, not native.
            "WINEDLLOVERRIDES": "amdhip64_7=b,n",
            "AMDNR_HIP_LIBRARY": str(hip),
            "AMDNR_HIP_TRACE": "1",
            "WINEDEBUG": "-all,+module,+loaddll",
            "HOME": str(tmp),
            "XDG_CACHE_HOME": str(tmp / "cache"),
            "XDG_CONFIG_HOME": str(tmp / "config"),
        })
        if proton is not None:
            # Invoke the actual Proton entry point, not just its bundled wine
            # binary. A private compatdata directory prevents any game prefix
            # writes; Proton itself adds its runtime library and DLL paths.
            compatdata = tmp / "compatdata"
            compatdata.mkdir(mode=0o700)
            env["STEAM_COMPAT_DATA_PATH"] = str(compatdata)
            # Proton owns compatdata/pfx; don't point WINEPREFIX at a
            # second location created for the standalone Wine test.
            env["WINEPREFIX"] = str(compatdata / "pfx")
            env["STEAM_COMPAT_CLIENT_INSTALL_PATH"] = str(
                Path.home() / ".steam/root")
            env["SteamAppId"] = "0"
            env["SteamGameId"] = "0"
            env["LD_LIBRARY_PATH"] = str(hip.parent) + (
                ":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
            command = [str(proton), "run", str(target)]
        else:
            command = [wine, str(target)]
        result = subprocess.run(command, cwd=tmp, env=env,
                                text=True, capture_output=True, timeout=timeout)
        # Proton often redirects a Windows process's stdout and stderr to
        # its internal logging sink. A fresh marker written only after the
        # actual GPU readback is a stronger success signal than exit code 0.
        marker = tmp / "hip7-smoke-pass.txt"
        marker_passed = (marker.is_file() and not marker.is_symlink() and
                         marker.read_text(encoding="ascii").strip() ==
                         "PASS: Wine PE -> Unix HIP -> GPU 2D round-trip")
        stdout_passed = "PASS: Wine PE -> Unix HIP -> GPU 2D round-trip" in result.stdout
        # Keep relevant Wine diagnostics before/after the failure, not just
        # the last noisy prefix-startup messages.
        lines = result.stderr.splitlines()
        keywords = ("amdhip", "unixlib", "unix call", "c0000135", "c0000142",
                    "err:module", "err:loaddll", "failed", "error", "not found",
                    "cannot load", "import_dll", "libamdhip")
        selected = [line[:1000] for line in lines if any(
            term in line.lower() for term in keywords)]
        return {"passed": result.returncode == 0 and marker_passed,
                "returncode": result.returncode,
                "gpu_validation_marker": marker_passed,
                "stdout_pass": stdout_passed,
                "stdout": result.stdout[-4500:],
                "stderr": result.stderr[-2000:],
                "relevant_wine_log": selected[-35:],
                "wine": wine if proton is None else None,
                "proton": str(proton) if proton is not None else None,
                "temporary_prefix": True, "game_files_modified": False}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path,
                        default=bridge.prepared_path(experimental_hip7=True))
    parser.add_argument("--wine", default="wine", help="Wine host binary (prefer Wine 11)")
    parser.add_argument("--proton", type=Path,
                        help="Full path to a Proton runner script; uses disposable compatdata")
    parser.add_argument("--compiler", default="winegcc")
    parser.add_argument("--timeout", type=int, default=120)
    options = parser.parse_args()
    try:
        report = smoke(options.package, wine=options.wine,
                       compiler=options.compiler, timeout=options.timeout,
                       proton=options.proton)
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        print(json.dumps({"passed": False, "error": str(error)}))
        return 1
    print(json.dumps(report, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
