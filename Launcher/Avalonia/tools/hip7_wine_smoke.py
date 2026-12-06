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
    char *slash = strrchr(marker, '\\');
    REQUIRE(slash != NULL, "test executable location");
    strcpy(slash + 1, "hip7-smoke-pass.txt");
    FILE *report = fopen(marker, "wb");
    REQUIRE(report != NULL, "open GPU validation marker");
    int wrote = fputs("PASS: Wine PE -> Unix HIP -> GPU 2D round-trip\n", report);
    int closed = fclose(report);
    REQUIRE(wrote >= 0 && closed == 0, "write GPU validation marker");
    puts("PASS: Wine PE -> Unix HIP -> GPU 2D round-trip");
    return 0;
}
"""


# Opt-in HIP7 verification. Descriptor layout follows AMD ROCm HIP 7
# driver_types.h and texture_types.h on x86-64. No HIP headers are copied to
# the repository, and the standalone PE remains compiler-independent.
HIP7_EXTENDED_TYPES = r"""
typedef struct { int x, y, z, w, f; } hip_channel_desc;
typedef struct {
    int resType;
    union {
        void *array;
        void *mipmap;
        struct { void *devPtr; hip_channel_desc desc; size_t sizeInBytes; } linear;
        struct {
            void *devPtr;
            hip_channel_desc desc;
            size_t width, height, pitchInBytes;
        } pitch2D;
    } res;
} hip_resource_desc;
typedef struct {
    int addressMode[3], filterMode, readMode, sRGB;
    float borderColor[4];
    int normalizedCoords;
    unsigned int maxAnisotropy;
    int mipmapFilterMode;
    float mipmapLevelBias, minMipmapLevelClamp, maxMipmapLevelClamp;
} hip_texture_desc;
_Static_assert(sizeof(hip_channel_desc) == 20, "HIP channel ABI mismatch");
_Static_assert(sizeof(hip_resource_desc) == 64, "HIP resource ABI mismatch");
_Static_assert(sizeof(hip_texture_desc) == 64, "HIP texture ABI mismatch");

typedef int (WINAPI *hip_memset_2d_async_t)(void *, size_t, int, size_t, size_t, void *);
typedef int (WINAPI *hip_memset_d16_async_t)(void *, unsigned short, size_t, void *);
typedef int (WINAPI *hip_sync_t)(void);
typedef int (WINAPI *hip_texture_create_t)(void **, const hip_resource_desc *,
                                            const hip_texture_desc *, const void *);
typedef int (WINAPI *hip_texture_destroy_t)(void *);

static int extended_status(const char *step, int code) {
    char path[MAX_PATH];
    DWORD length = GetModuleFileNameA(NULL, path, sizeof(path));
    if (length && length < sizeof(path)) {
        char *slash = strrchr(path, '\\');
        if (slash) {
            strcpy(slash + 1, "hip7-extended-status.txt");
            FILE *out = fopen(path, "wb");
            if (out) {
                fprintf(out, "%s: %d\n", step, code);
                fclose(out);
            }
        }
    }
    if (code) fprintf(stderr, "FAIL: HIP7 %s returned %d\n", step, code);
    return code;
}
#define EXT_OK(label, call) do { if (extended_status(label, (call))) return 1; } while (0)
"""

HIP7_EXTENDED_BODY = r"""
    /* Async memory calls must synchronize before any host readback. */
    hip_memset_2d_async_t fill_async = (hip_memset_2d_async_t)GetProcAddress(
        dll, "hipMemset2DAsync");
    hip_memset_d16_async_t fill16_async = (hip_memset_d16_async_t)GetProcAddress(
        dll, "hipMemsetD16Async");
    hip_sync_t synchronize = (hip_sync_t)GetProcAddress(dll, "hipDeviceSynchronize");
    hip_texture_create_t create_texture = (hip_texture_create_t)GetProcAddress(
        dll, "hipCreateTextureObject");
    hip_texture_destroy_t destroy_texture = (hip_texture_destroy_t)GetProcAddress(
        dll, "hipDestroyTextureObject");
    if (!(fill_async && fill16_async && synchronize && create_texture && destroy_texture)) {
        extended_status("missing HIP7 Windows export", -1);
        return 1;
    }
    EXT_OK("hipMemset2DAsync", fill_async(device, pitch, 0x3c, 16, 2, NULL));
    EXT_OK("hipDeviceSynchronize after 2D async", synchronize());
    unsigned char async_bytes[32] = {0};
    EXT_OK("hipMemcpy2D after 2D async",
           copy(async_bytes, 16, device, pitch, 16, 2, 2));
    for (size_t i = 0; i < sizeof(async_bytes); ++i) {
        if (async_bytes[i] != 0x3c) {
            extended_status("hipMemset2DAsync readback mismatch", -1);
            return 1;
        }
    }

    /* Write eight 16-bit words to the first row and verify actual bytes. */
    EXT_OK("hipMemsetD16Async", fill16_async(device, 0x1234, 8, NULL));
    EXT_OK("hipDeviceSynchronize after D16 async", synchronize());
    unsigned char short_bytes[16] = {0};
    EXT_OK("hipMemcpy2D after D16 async",
           copy(short_bytes, 16, device, pitch, 16, 1, 2));
    for (size_t i = 0; i < sizeof(short_bytes); ++i) {
        if (short_bytes[i] != ((i & 1) ? 0x12 : 0x34)) {
            extended_status("hipMemsetD16Async readback mismatch", -1);
            return 1;
        }
    }

    /* Exercise host->device->host HIP2D copies with different pitches and
       row-dependent data. Uniform memset cannot detect row-stride bugs. */
    unsigned char rows_in[2 * 23];
    unsigned char rows_out[2 * 29];
    memset(rows_in, 0xee, sizeof(rows_in));
    memset(rows_out, 0xa5, sizeof(rows_out));
    for (size_t row = 0; row < 2; ++row)
        for (size_t col = 0; col < 16; ++col)
            rows_in[row * 23 + col] = (unsigned char)(row * 73 + col * 7);
    EXT_OK("hipMemcpy2D host->device pitched rows",
           copy(device, pitch, rows_in, 23, 16, 2, 1));
    EXT_OK("hipMemcpy2D device->host pitched rows",
           copy(rows_out, 29, device, pitch, 16, 2, 2));
    for (size_t row = 0; row < 2; ++row) {
        for (size_t col = 0; col < 16; ++col)
            if (rows_out[row * 29 + col] != rows_in[row * 23 + col]) {
                extended_status("hipMemcpy2D pitched row mismatch", -1);
                return 1;
            }
        for (size_t col = 16; col < 29; ++col)
            if (rows_out[row * 29 + col] != 0xa5) {
                extended_status("hipMemcpy2D touched host padding", -1);
                return 1;
            }
    }

    /* A real pitched 2D texture descriptor, not a null-pointer export probe.
       This exercises ROCm image object creation but not a texture fetch kernel. */
    hip_resource_desc resource = {0};
    resource.resType = 3; /* hipResourceTypePitch2D */
    resource.res.pitch2D.devPtr = device;
    resource.res.pitch2D.desc.x = 8;
    resource.res.pitch2D.desc.f = 1; /* hipChannelFormatKindUnsigned */
    resource.res.pitch2D.width = 16;
    resource.res.pitch2D.height = 2;
    resource.res.pitch2D.pitchInBytes = pitch;
    hip_texture_desc texture = {0};
    texture.addressMode[0] = 1; /* hipAddressModeClamp */
    texture.addressMode[1] = 1;
    texture.addressMode[2] = 1;
    void *object = NULL;
    EXT_OK("hipCreateTextureObject",
           create_texture(&object, &resource, &texture, NULL));
    if (!object) {
        extended_status("hipCreateTextureObject returned null object", -1);
        return 1;
    }
    EXT_OK("hipDestroyTextureObject", destroy_texture(object));
    EXT_OK("HIP7 memory and texture validations", 0);
"""


def smoke_source(extended: bool = False) -> str:
    if not extended:
        return SMOKE_C
    if SMOKE_C.count("int main(void) {") != 1 or SMOKE_C.count(
            "    int free_result = release(device);") != 1:
        raise ValueError("Unexpected HIP smoke test source layout.")
    return (SMOKE_C.replace("int main(void) {",
                            HIP7_EXTENDED_TYPES + "\nint main(void) {", 1)
            .replace("    int free_result = release(device);",
                     HIP7_EXTENDED_BODY + "\n    int free_result = release(device);", 1)
            .replace("PASS: Wine PE -> Unix HIP -> GPU 2D round-trip",
                     "PASS: Wine PE -> Unix HIP -> GPU HIP7 extended round-trip"))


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
          timeout: int = 120, proton: Path | None = None,
          extended: bool = False) -> dict:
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
        source.write_text(smoke_source(extended), encoding="utf-8")
        build = subprocess.run([compiler, "-b", "x86_64-w64-mingw32", "-m64",
                                "-O2", str(source), "-o", str(target)],
                               cwd=tmp, capture_output=True, text=True, timeout=timeout)
        if build.returncode:
            raise ValueError("PE smoke program compilation failed: " +
                             (build.stdout + "\n" + build.stderr)[-3500:])
        if not target.is_file():
            raise ValueError("Wine compiler did not generate an x64 PE executable.")
        with target.open("rb") as executable:
            if executable.read(2) != b"MZ":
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
        expected = ("PASS: Wine PE -> Unix HIP -> GPU HIP7 extended round-trip"
                    if extended else "PASS: Wine PE -> Unix HIP -> GPU 2D round-trip")
        marker = tmp / "hip7-smoke-pass.txt"
        marker_passed = (marker.is_file() and not marker.is_symlink() and
                         marker.read_text(encoding="ascii").strip() == expected)
        stdout_passed = expected in result.stdout
        extended_file = tmp / "hip7-extended-status.txt"
        extended_status = (extended_file.read_text(encoding="utf-8").strip()[:300]
                           if extended and extended_file.is_file() and
                           not extended_file.is_symlink() else None)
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
                "extended": extended,
                "extended_status": extended_status,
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
    parser.add_argument("--extended", action="store_true",
                        help="Also test HIP7 async memset and pitched 2D texture lifecycle")
    options = parser.parse_args()
    try:
        report = smoke(options.package, wine=options.wine,
                       compiler=options.compiler, timeout=options.timeout,
                       proton=options.proton, extended=options.extended)
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        print(json.dumps({"passed": False, "error": str(error)}))
        return 1
    print(json.dumps(report, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
