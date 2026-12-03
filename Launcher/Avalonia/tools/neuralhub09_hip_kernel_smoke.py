#!/usr/bin/env python3
"""Real AMD GPU HIP code-object dispatch through the reviewed Wine HIP bridge.

Compile an ORIGINAL trivial HIP kernel for the GPU actually reported by ROCm.
The PE guest calls the bridge's hipModuleLoadData, hipModuleGetFunction,
hipModuleLaunchKernel, hipMemcpy and validates computed bytes. This is an
opt-in, disposable Proton integration test, not NeuralHub model execution.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import struct
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.proton_d3d12_hip_probe import verify_package
from tools import hip_gpu_arch, neuralhub09_hip7_bridge as dedicated

KERNEL = r"""
#include <hip/hip_runtime.h>
extern "C" __global__ void amdnr_hip_compute(unsigned int *data, unsigned int seed) {
    unsigned int i = blockIdx.x * blockDim.x + threadIdx.x;
    if (i < 64) data[i] = seed + i * 7u;
}
"""

GUEST = r"""
#include <windows.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef int (WINAPI *hip_init_t)(unsigned int);
typedef int (WINAPI *hip_count_t)(int *);
typedef int (WINAPI *hip_set_device_t)(int);
typedef int (WINAPI *hip_device_pci_t)(char *, int, int);
typedef int (WINAPI *hip_malloc_t)(void **, size_t);
typedef int (WINAPI *hip_free_t)(void *);
typedef int (WINAPI *hip_module_load_data_t)(void **, const void *);
typedef int (WINAPI *hip_module_get_t)(void **, void *, const char *);
typedef int (WINAPI *hip_module_launch_t)(void *, unsigned int, unsigned int, unsigned int,
    unsigned int, unsigned int, unsigned int, unsigned int, void *, void **, void **);
typedef int (WINAPI *hip_occupancy_t)(int *, void *, int, size_t);
typedef int (WINAPI *hip_module_unload_t)(void *);
typedef int (WINAPI *hip_sync_t)(void);
typedef int (WINAPI *hip_copy_t)(void *, const void *, size_t, int);
static void stage(const char *text, int code) {
    FILE *f = fopen("hip7-kernel-stage.txt", "wb");
    if (f) { fprintf(f, "%s: %d\n", text, code); fclose(f); }
    fprintf(stderr, "HIP7 module %s: %d\n", text, code);
}
#define REQUIRE(label, call) do { int e = (call); if (e) { stage(label, e); return 1; } } while (0)
int main(int argc, char **argv) {
    if (argc != 3 && argc != 4) { stage("missing compiled HSACO or selected PCI", -1); return 1; }
    HMODULE h = LoadLibraryA("amdhip64_7.dll");
    if (!h) { stage("load Windows HIP bridge", (int)GetLastError()); return 1; }
    hip_init_t init = (hip_init_t)GetProcAddress(h, "hipInit");
    hip_count_t count = (hip_count_t)GetProcAddress(h, "hipGetDeviceCount");
    hip_set_device_t set_device = (hip_set_device_t)GetProcAddress(h, "hipSetDevice");
    hip_device_pci_t get_pci = (hip_device_pci_t)GetProcAddress(h, "hipDeviceGetPCIBusId");
    hip_malloc_t alloc = (hip_malloc_t)GetProcAddress(h, "hipMalloc");
    hip_free_t release = (hip_free_t)GetProcAddress(h, "hipFree");
    hip_module_load_data_t load_data = (hip_module_load_data_t)GetProcAddress(h, "hipModuleLoadData");
    hip_module_get_t get = (hip_module_get_t)GetProcAddress(h, "hipModuleGetFunction");
    hip_module_launch_t launch = (hip_module_launch_t)GetProcAddress(h, "hipModuleLaunchKernel");
    hip_module_unload_t unload = (hip_module_unload_t)GetProcAddress(h, "hipModuleUnload");
    hip_sync_t sync = (hip_sync_t)GetProcAddress(h, "hipDeviceSynchronize");
    hip_copy_t copy = (hip_copy_t)GetProcAddress(h, "hipMemcpy");
    if (!(init && count && set_device && alloc && release && load_data && get &&
          launch && unload && sync && copy)) {
        stage("missing HIP module or launch export", -1); return 1;
    }
    if (argc == 4) {
        hip_count_t runtime_version = (hip_count_t)GetProcAddress(h, "hipRuntimeGetVersion");
        hip_count_t driver_version = (hip_count_t)GetProcAddress(h, "hipDriverGetVersion");
        if (!runtime_version || !driver_version) { stage("missing HIP version exports", -1); return 1; }
        int runtime_raw = 0, driver_raw = 0;
        REQUIRE("hipRuntimeGetVersion", runtime_version(&runtime_raw));
        REQUIRE("hipDriverGetVersion", driver_version(&driver_raw));
        if (runtime_raw <= 0 || driver_raw <= 0) { stage("invalid HIP version result", -1); return 1; }
        fprintf(stderr, "HIP versions runtime=%d driver=%d\n", runtime_raw, driver_raw);
    }
    REQUIRE("hipInit", init(0));
    int devices = 0;
    REQUIRE("hipGetDeviceCount", count(&devices));
    if (devices < 1) { stage("no HIP GPU", -1); return 1; }
    int selected = -1;
    if (strcmp(argv[2], "sole") == 0) {
        if (devices != 1) {
            stage("HIP GPU is ambiguous without PCI identity", -1); return 1;
        }
        selected = 0;
    } else {
        if (!get_pci) { stage("hipDeviceGetPCIBusId missing", -1); return 1; }
        for (int i = 0; i < devices; ++i) {
            char pci[64] = {0};
            REQUIRE("hipDeviceGetPCIBusId", get_pci(pci, sizeof(pci), i));
            if (_stricmp(pci, argv[2]) == 0) {
                if (selected >= 0) { stage("duplicate HIP PCI GPU", -1); return 1; }
                selected = i;
            }
        }
        if (selected < 0) {
            stage("Selected Vulkan/DRM PCI GPU missing from HIP", -1); return 1;
        }
    }
    REQUIRE("hipSetDevice(selected PCI GPU)", set_device(selected));
    void *dev = NULL;
    REQUIRE("hipMalloc", alloc(&dev, 64 * sizeof(uint32_t)));
    /* The reviewed HIP7 bridge exports hipModuleLoadData, not the
       pathname-based hipModuleLoad API. Read a bounded HSACO from the
       disposable scratch dir and pass its bytes to the real bridge. */
    FILE *object_file = fopen(argv[1], "rb");
    if (!object_file) { stage("cannot open selected GPU HSACO", -1); return 1; }
    if (fseek(object_file, 0, SEEK_END) != 0) {
        fclose(object_file); stage("HSACO seek failed", -1); return 1;
    }
    long object_size = ftell(object_file);
    if (object_size < 64 || object_size > 16 * 1024 * 1024 ||
        fseek(object_file, 0, SEEK_SET) != 0) {
        fclose(object_file); stage("HSACO size invalid", -1); return 1;
    }
    void *code_object = malloc((size_t)object_size);
    if (!code_object || fread(code_object, 1, (size_t)object_size, object_file) != (size_t)object_size) {
        fclose(object_file); free(code_object);
        stage("HSACO read failed", -1); return 1;
    }
    fclose(object_file);
    void *module = NULL;
    int loaded = load_data(&module, code_object);
    free(code_object);
    REQUIRE("hipModuleLoadData(selected GPU HSACO)", loaded);
    if (!module) { stage("hipModuleLoad returned null", -1); return 1; }
    void *function = NULL;
    REQUIRE("hipModuleGetFunction", get(&function, module, "amdnr_hip_compute"));
    if (!function) { stage("hipModuleGetFunction returned null", -1); return 1; }
    if (argc == 4) {
        hip_occupancy_t occupancy = (hip_occupancy_t)GetProcAddress(h,
            "hipModuleOccupancyMaxActiveBlocksPerMultiprocessor");
        if (!occupancy) { stage("missing HIP occupancy export", -1); return 1; }
        int blocks = 0;
        REQUIRE("hipModuleOccupancyMaxActiveBlocksPerMultiprocessor",
                occupancy(&blocks, function, 64, 0));
        if (blocks <= 0) { stage("invalid HIP occupancy result", blocks); return 1; }
        fprintf(stderr, "HIP occupancy blocks: %d\n", blocks);
    }
    const uint32_t seed = 41;
    void *args[] = { &dev, (void *)&seed };
    REQUIRE("hipModuleLaunchKernel(selected GPU)", launch(
        function, 1, 1, 1, 64, 1, 1, 0, NULL, args, NULL));
    REQUIRE("hipDeviceSynchronize", sync());
    uint32_t host[64] = {0};
    REQUIRE("hipMemcpy(kernel D2H)", copy(host, dev, sizeof(host), 2));
    for (unsigned int i = 0; i < 64; ++i) {
        if (host[i] != seed + i * 7u) {
            stage("HIP kernel arithmetic mismatch", (int)i); return 1;
        }
    }
    REQUIRE("hipModuleUnload", unload(module));
    REQUIRE("hipFree", release(dev));
    stage("HIP PE module launch and readback passed", 0);
    return 0;
}
"""


def normalize_code_object(path: Path, arch: str) -> str:
    """Normalize our locally compiled kernel, never a proprietary host payload."""
    arch = hip_gpu_arch.validate_arch(arch)
    if not 4 <= path.stat().st_size <= 16 * 1024 * 1024:
        raise ValueError("Compiled HIP code object exceeds inspection limits.")
    data = path.read_bytes()
    if data.startswith(b"\x7fELF"):
        return "raw_elf"
    magic = b"__CLANG_OFFLOAD_BUNDLE__"
    if not data.startswith(magic):
        raise ValueError("Unsupported HIP compiler output header: " + data[:32].hex())
    cursor = len(magic)
    if len(data) < cursor + 8:
        raise ValueError("Truncated HIP offload bundle.")
    count = struct.unpack_from("<Q", data, cursor)[0]
    cursor += 8
    if not 1 <= count <= 256:
        raise ValueError("Invalid HIP offload bundle count.")
    entries = []
    for _ in range(count):
        if cursor + 24 > len(data):
            raise ValueError("Truncated HIP offload descriptor.")
        offset, size, name_len = struct.unpack_from("<QQQ", data, cursor)
        cursor += 24
        if not 1 <= name_len <= 256 or cursor + name_len > len(data):
            raise ValueError("Invalid HIP offload target length.")
        target = data[cursor:cursor + name_len].decode("ascii")
        cursor += name_len
        entries.append((offset, size, target))
    matches = []
    for offset, size, target in entries:
        if offset < cursor or offset + size > len(data):
            raise ValueError("Invalid HIP offload payload extent.")
        if target.startswith(("hip-", "hipv4-")) and target.split("--")[-1].split(":")[0] == arch:
            payload = data[offset:offset + size]
            if not payload.startswith(b"\x7fELF"):
                raise ValueError("Matching HIP payload is not ELF.")
            matches.append(payload)
    if len(matches) != 1:
        raise ValueError("Expected one HIP code object for " + arch +
                         "; targets: " + ", ".join(t for _, _, t in entries))
    path.write_bytes(matches[0])
    return "clang_offload_bundle"


def probe(proton: Path, package: Path | None, *, gpu_arch: str = "auto",
          native_hip: Path | None = None, linux_bundle: Path | None = None,
          hipcc: str = "hipcc", winegcc: str = "winegcc", timeout: int = 180,
          steam_client: Path | None = None) -> dict:
    # The GPU identity comes from local DRM/ROCm, never a guess based on
    # a marketing name or the user manually typing an ISA code.
    selection = hip_gpu_arch.select_local_gpu()
    selected_arch = selection["arch"]
    if gpu_arch != "auto" and hip_gpu_arch.validate_arch(gpu_arch) != selected_arch:
        raise ValueError("Requested HIP ISA does not match the automatically selected GPU.")
    if not 30 <= timeout <= 600:
        raise ValueError("HIP kernel smoke timeout must be 30–600 seconds.")
    proton = Path(proton).expanduser().resolve(strict=True)
    if proton.name != "proton" or not proton.is_file() or not os.access(proton, os.X_OK):
        raise ValueError("Select an executable Proton launcher named proton.")
    standalone = native_hip is not None or linux_bundle is not None
    if linux_bundle is not None:
        if native_hip is not None or package is not None:
            raise ValueError("Choose only the automated Linux bundle.")
        bundle = linux_bundle.expanduser().absolute()
        if any(p.is_symlink() for p in (bundle, *bundle.parents)):
            raise ValueError("Refusing redirected compatibility bundle.")
        marker = bundle / "linux-compatibility.json"
        if marker.is_symlink() or not marker.is_file() or marker.stat().st_size > 262144:
            raise ValueError("Missing or invalid compatibility receipt.")
        record = json.loads(marker.read_text(encoding="utf-8"))
        if record.get("status") != "compatibility_bundle_prepared" or record.get("proton") != str(proton):
            raise ValueError("Bundle was not prepared for this Proton runner.")
        files = record.get("files", {})
        required = {"hip/x86_64-windows/amdhip64_7.dll", "hip/x86_64-unix/amdhip64_7.so",
                    "hip/x86_64-unix/libamdnr_signal_guard.so", "hip/native-libs/libamdhip64.so.7"}
        if not isinstance(files, dict) or not required <= set(files):
            raise ValueError("Incomplete compatibility receipt.")
        import hashlib
        for relative, expected in files.items():
            rel = Path(relative)
            if rel.is_absolute() or ".." in rel.parts:
                raise ValueError("Unsafe bundle receipt path.")
            candidate = bundle / rel
            if any(p.is_symlink() for p in (candidate, *candidate.parents)) or not candidate.is_file():
                raise ValueError("Missing or redirected bundle file: " + relative)
            with candidate.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                    raise ValueError("Modified bundle file: " + relative)
        root = bundle / "hip"
        dll = root / "x86_64-windows/amdhip64_7.dll"
        unix = root / "x86_64-unix/amdhip64_7.so"
        hip = root / "native-libs/libamdhip64.so.7"
    elif standalone:
        if package is not None:
            raise ValueError("Choose either a legacy package or the dedicated bridge.")
        report = dedicated.status()
        if not report["ready"]:
            raise ValueError("Dedicated HIP7 bridge receipt is missing or invalid.")
        root = dedicated.destination()
        dll = root / "amdhip64_7.dll"
        hip = native_hip.expanduser().resolve(strict=True)
        if not hip.is_file() or not hip.name.startswith("libamdhip64.so.7"):
            raise ValueError("Select the installed native ROCm HIP7 shared library.")
        with hip.open("rb") as stream:
            if stream.read(4) != b"\x7fELF":
                raise ValueError("Native HIP7 library is not ELF.")
    else:
        if package is None:
            raise ValueError("Select a verified HIP7 package or native HIP7 library.")
        dll, unix, hip = verify_package(Path(package))
    if not shutil.which(hipcc) or not shutil.which(winegcc):
        raise ValueError("Kernel acceptance check requires installed hipcc and winegcc.")
    with tempfile.TemporaryDirectory(prefix="amdnr-hip7-kernel-") as work:
        scratch = Path(work)
        source = scratch / "kernel.hip"
        object_file = scratch / "kernel.hsaco"
        guest = scratch / "kernel-guest.c"
        exe = scratch / "kernel-guest.exe"
        source.write_text(KERNEL, encoding="utf-8")
        guest.write_text(GUEST, encoding="utf-8")
        kernel_build = subprocess.run(
            [hipcc, "--genco", "--offload-arch=" + selected_arch, "-O2", "-x", "hip",
             str(source), "-o", str(object_file)],
            cwd=scratch, capture_output=True, text=True, timeout=timeout, check=False)
        if kernel_build.returncode or not object_file.is_file():
            raise ValueError("HIP " + selected_arch + " code-object compilation failed: " +
                             (kernel_build.stdout + "\n" + kernel_build.stderr)[-3000:])
        code_object_format = normalize_code_object(object_file, selected_arch)
        wine_build = subprocess.run(
            [winegcc, "-b", "x86_64-w64-mingw32", "-m64", "-O2",
             str(guest), "-o", str(exe)],
            cwd=scratch, capture_output=True, text=True, timeout=timeout, check=False)
        if wine_build.returncode or not exe.is_file():
            raise ValueError("Windows HIP module guest compilation failed: " +
                             (wine_build.stdout + "\n" + wine_build.stderr)[-3000:])
        with exe.open("rb") as stream:
            if stream.read(2) != b"MZ":
                raise ValueError("winegcc did not emit an x64 PE guest.")
        shutil.copy2(dll, scratch / "amdhip64_7.dll")
        if standalone and linux_bundle is None:
            layout = scratch / "bridge"
            unix_dir = layout / "x86_64-unix"
            pe_dir = layout / "x86_64-windows"
            unix_dir.mkdir(parents=True)
            pe_dir.mkdir()
            for name in ("amdhip64_7.so", "libamdnr_signal_guard.so"):
                shutil.copy2(root / name, unix_dir / name)
            shutil.copy2(dll, pe_dir / dll.name)
            unix = unix_dir / "amdhip64_7.so"
        compat = scratch / "compatdata"
        compat.mkdir(mode=0o700)
        env = os.environ.copy()
        env.update({
            "HOME": str(scratch),
            "XDG_CACHE_HOME": str(scratch / "cache"),
            "XDG_CONFIG_HOME": str(scratch / "config"),
            "STEAM_COMPAT_DATA_PATH": str(compat),
            "STEAM_COMPAT_CLIENT_INSTALL_PATH": str(steam_client or (Path.home() / ".steam/root")),
            "WINEPREFIX": str(compat / "pfx"),
            "WINEARCH": "win64",
            "SteamAppId": "0", "SteamGameId": "0",
            "WINEDLLPATH": str(unix.parent.parent),
            "WINEDLLOVERRIDES": "amdhip64_7=b,n",
            "AMDNR_HIP_LIBRARY": str(hip),
        })
        env["LD_LIBRARY_PATH"] = str(hip.parent) + (
            ":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
        # Proton's default Z: mapping resolves the scratch host path. This
        # is NOT the game's Steam prefix and is never a user-selected path.
        guest_hsaco = "Z:" + str(object_file).replace("/", "\\")
        # Always bind HIP runtime device selection to the PCI GPU that the
        # system graphics selector picked, not hardcoded HIP device 0.
        guest_pci = selection["pci"] or "sole"
        finished = subprocess.run(
            [str(proton), "run", str(exe), guest_hsaco, guest_pci] +
            (["occupancy"] if standalone else []),
            cwd=scratch, env=env, capture_output=True, text=True,
            timeout=timeout, check=False)
        marker = scratch / "hip7-kernel-stage.txt"
        stage = (marker.read_text(encoding="utf-8").strip()[:250]
                 if marker.is_file() and not marker.is_symlink() else None)
        passed = finished.returncode == 0 and stage == (
            "HIP PE module launch and readback passed: 0")
        return {
            "passed": passed, "status": "hip_kernel_passed" if passed else "hip_kernel_failed",
            "stage": stage, "returncode": finished.returncode,
            "gpu_arch": selected_arch,
            "compiler_output_format": code_object_format,
            "gpu_pci": selection["pci"],
            "gpu_selection": selection["selection"],
            "windows_hip_module_launch": True,
            "hip_kernel_execution_verified": passed,
            "occupancy_verified": passed and standalone,
            "dedicated_bridge": standalone,
            "automated_linux_bundle": str(bundle) if linux_bundle is not None else None,
            "neuralhub_rendering_verified": False, "game_files_modified": False,
            "temporary_prefix": True, "proton": str(proton),
            "stderr_tail": finished.stderr[-2500:],
        }


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--proton", type=Path, required=True)
    modes = p.add_mutually_exclusive_group(required=True)
    modes.add_argument("--package", type=Path)
    modes.add_argument("--native-hip", type=Path, help="Use verified dedicated bridge with installed ROCm HIP7 library")
    modes.add_argument("--linux-bundle", type=Path, help="Test the exact generated Linux compatibility bundle")
    p.add_argument("--arch", default="auto", help="auto selects the only ROCm GPU; explicit gfx target must be present")
    p.add_argument("--hipcc", default="hipcc")
    p.add_argument("--winegcc", default="winegcc")
    args = p.parse_args()
    try:
        result = probe(args.proton, args.package, gpu_arch=args.arch,
                       hipcc=args.hipcc, winegcc=args.winegcc, native_hip=args.native_hip, linux_bundle=args.linux_bundle)
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        print(json.dumps({"passed": False, "error": str(error)}))
        return 1
    print(json.dumps(result, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
