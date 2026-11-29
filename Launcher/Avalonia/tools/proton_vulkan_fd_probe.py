#!/usr/bin/env python3
"""Read-only guest-Vulkan external-memory FD exposure probe for Wine/Proton.

This is NOT a D3D12 -> HIP import, and it never patches Proton or a game.
A successful result only establishes that VK_KHR_external_memory_fd is
advertised to a Windows Vulkan client by the selected Wine/Proton runner.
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

PROBE_C = r"""
#include <windows.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Vulkan 1.0 core ABI only; no external Vulkan headers or Vulkan SDK needed. */
typedef void *VkInstance;
typedef void *VkPhysicalDevice;
typedef struct { char extensionName[256]; uint32_t specVersion; } VkExtensionProperties;
typedef struct {
    uint32_t sType;
    const void *pNext;
    uint32_t flags;
    const void *pApplicationInfo;
    uint32_t enabledLayerCount;
    const char *const *ppEnabledLayerNames;
    uint32_t enabledExtensionCount;
    const char *const *ppEnabledExtensionNames;
} VkInstanceCreateInfo;
typedef int32_t (WINAPI *vk_create_t)(const VkInstanceCreateInfo *, const void *, VkInstance *);
typedef int32_t (WINAPI *vk_enum_phys_t)(VkInstance, uint32_t *, VkPhysicalDevice *);
typedef int32_t (WINAPI *vk_enum_ext_t)(VkPhysicalDevice, const char *, uint32_t *, VkExtensionProperties *);
typedef void (WINAPI *vk_destroy_t)(VkInstance, const void *);

static void save_status(const char *state, const char *detail) {
    char path[MAX_PATH];
    DWORD size = GetModuleFileNameA(NULL, path, sizeof(path));
    if (!size || size >= sizeof(path)) return;
    char *slash = strrchr(path, '\\');
    if (!slash) return;
    strcpy(slash + 1, "vulkan-fd-status.txt");
    FILE *f = fopen(path, "wb");
    if (!f) return;
    fprintf(f, "%s: %s\n", state, detail);
    fclose(f);
}

int main(void) {
    HMODULE loader = LoadLibraryA("vulkan-1.dll");
    if (!loader) { save_status("error", "vulkan-1.dll unavailable"); return 3; }
    vk_create_t create = (vk_create_t)GetProcAddress(loader, "vkCreateInstance");
    vk_enum_phys_t enumerate = (vk_enum_phys_t)GetProcAddress(loader, "vkEnumeratePhysicalDevices");
    vk_enum_ext_t extensions = (vk_enum_ext_t)GetProcAddress(loader, "vkEnumerateDeviceExtensionProperties");
    vk_destroy_t destroy = (vk_destroy_t)GetProcAddress(loader, "vkDestroyInstance");
    if (!(create && enumerate && extensions && destroy)) {
        save_status("error", "missing core Vulkan entrypoint"); return 3;
    }
    VkInstanceCreateInfo info = {0};
    info.sType = 1; /* VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO */
    VkInstance instance = NULL;
    int32_t rc = create(&info, NULL, &instance);
    if (rc || !instance) {
        char reason[80]; snprintf(reason, sizeof(reason), "vkCreateInstance: %d", rc);
        save_status("error", reason); return 3;
    }
    uint32_t count = 0;
    rc = enumerate(instance, &count, NULL);
    if (rc || !count || count > 32) {
        save_status("error", "no accessible Vulkan physical devices");
        destroy(instance, NULL); return 3;
    }
    VkPhysicalDevice *devices = calloc(count, sizeof(*devices));
    if (!devices) { save_status("error", "allocation failure"); destroy(instance, NULL); return 3; }
    rc = enumerate(instance, &count, devices);
    if (rc) { save_status("error", "vkEnumeratePhysicalDevices failed");
              free(devices); destroy(instance, NULL); return 3; }
    int found = 0;
    for (uint32_t i = 0; i < count; ++i) {
        uint32_t n = 0;
        rc = extensions(devices[i], NULL, &n, NULL);
        if (rc || !n || n > 1024) continue;
        VkExtensionProperties *props = calloc(n, sizeof(*props));
        if (!props) continue;
        rc = extensions(devices[i], NULL, &n, props);
        if (!rc) for (uint32_t j = 0; j < n; ++j)
            if (!strcmp(props[j].extensionName, "VK_KHR_external_memory_fd")) found = 1;
        free(props);
    }
    free(devices);
    destroy(instance, NULL);
    if (found) {
        save_status("exposed", "VK_KHR_external_memory_fd");
        return 0;
    }
    save_status("hidden", "VK_KHR_external_memory_fd");
    return 2;
}
"""


def probe(proton: Path, compiler: str = "winegcc", timeout: int = 120) -> dict:
    if timeout < 10 or timeout > 600:
        raise ValueError("Timeout must be between 10 and 600 seconds.")
    proton = proton.expanduser().resolve(strict=True)
    if proton.name != "proton" or not proton.is_file() or not os.access(proton, os.X_OK):
        raise ValueError("--proton must be an executable Proton launcher named 'proton'")
    if not shutil.which(compiler):
        raise ValueError("winegcc compiler is required")
    with tempfile.TemporaryDirectory(prefix="amdnr-vulkan-fd-") as directory:
        root = Path(directory)
        source = root / "probe.c"
        program = root / "probe.exe"
        source.write_text(PROBE_C, encoding="utf-8")
        build = subprocess.run(
            [compiler, "-b", "x86_64-w64-mingw32", "-m64", "-O2",
             str(source), "-o", str(program)],
            cwd=root, capture_output=True, text=True, timeout=timeout)
        if build.returncode:
            raise ValueError("Vulkan PE probe compilation failed: " +
                             (build.stdout + "\n" + build.stderr)[-3000:])
        if not program.is_file() or program.read_bytes()[:2] != b"MZ":
            raise ValueError("Expected Windows PE test executable")
        compat = root / "compatdata"
        compat.mkdir(mode=0o700)
        env = os.environ.copy()
        env.update({
            "STEAM_COMPAT_DATA_PATH": str(compat),
            "STEAM_COMPAT_CLIENT_INSTALL_PATH": str(Path.home() / ".steam/root"),
            "WINEPREFIX": str(compat / "pfx"),
            "WINEARCH": "win64",
            "SteamAppId": "0",
            "SteamGameId": "0",
            "HOME": str(root),
            "XDG_CACHE_HOME": str(root / "cache"),
            "XDG_CONFIG_HOME": str(root / "config"),
            "WINEDEBUG": "-all",
        })
        result = subprocess.run(
            [str(proton), "run", str(program)], cwd=root, env=env,
            capture_output=True, text=True, timeout=timeout)
        status_file = root / "vulkan-fd-status.txt"
        status = (status_file.read_text(encoding="ascii").strip()[:250]
                  if status_file.is_file() and not status_file.is_symlink() else None)
        exposed = status == "exposed: VK_KHR_external_memory_fd"
        return {
            "vulkan_fd_exposed_to_guest": exposed,
            "status": status,
            "returncode": result.returncode,
            "proton": str(proton),
            "stderr_tail": result.stderr[-1500:],
            "temporary_prefix": True,
            "game_files_modified": False,
            "note": ("Guest extension visibility only; does not prove D3D12 "
                     "CreateSharedHandle -> HIP import or NeuralHub rendering."),
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--proton", type=Path, required=True)
    parser.add_argument("--compiler", default="winegcc")
    parser.add_argument("--timeout", type=int, default=120)
    options = parser.parse_args()
    try:
        report = probe(options.proton, compiler=options.compiler, timeout=options.timeout)
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        print(json.dumps({"vulkan_fd_exposed_to_guest": False, "error": str(error)}))
        return 1
    print(json.dumps(report, indent=2))
    # "hidden" is a valid negative probe result, not a harness failure.
    return 0 if report["status"] in (
        "exposed: VK_KHR_external_memory_fd",
        "hidden: VK_KHR_external_memory_fd") else 1


if __name__ == "__main__":
    sys.exit(main())
