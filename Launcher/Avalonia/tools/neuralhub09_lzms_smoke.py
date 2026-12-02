#!/usr/bin/env python3
"""Compare original NeuralHub LZMS bytes through the generated Cabinet proxy.

Runs only our own PE test executable in a temporary Proton prefix. No game,
vendor host execution, GPU execution, or shared Proton installation changes.
"""
from __future__ import annotations

import argparse
import ctypes as C
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import neuralhub09_lzms_inventory as inventory
from tools import neuralhub09_r30_preflight as check
from tools.neuralhub_lzms import build_cabinet_proxy as cabinet

GUEST = r"""
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
typedef BOOL (WINAPI *create_fn)(DWORD, void *, void **);
typedef BOOL (WINAPI *decode_fn)(void *, const void *, SIZE_T, void *, SIZE_T, SIZE_T *);
typedef BOOL (WINAPI *close_fn)(void *);
typedef HRESULT (WINAPI *version_fn)(void *);
int main(void) {
    HMODULE mod = LoadLibraryW(L"cabinet.dll");
    if (!mod) return 10;
    create_fn create = (create_fn)GetProcAddress(mod,"CreateDecompressor");
    decode_fn decode = (decode_fn)GetProcAddress(mod,"Decompress");
    close_fn close = (close_fn)GetProcAddress(mod,"CloseDecompressor");
    version_fn version = (version_fn)GetProcAddress(mod,"DllGetVersion");
    if (!create || !decode || !close || !version) return 11;
    DWORD ver[5] = {sizeof(ver),0,0,0,0};
    if (FAILED(version(ver))) return 12;
    FILE *f = fopen("compressed.bin","rb");
    if (!f || fseek(f,0,SEEK_END)) return 13;
    long size = ftell(f);
    if (size <= 0 || size > 64*1024*1024 || fseek(f,0,SEEK_SET)) return 14;
    void *in = malloc(size);
    if (!in || fread(in,1,size,f)!=(size_t)size) return 15;
    fclose(f);
    void *handle = NULL;
    if (!create(5,NULL,&handle)) return 16;
    SIZE_T needed=0, written=0;
    SetLastError(0);
    if (decode(handle,in,size,NULL,0,&needed) || GetLastError()!=ERROR_INSUFFICIENT_BUFFER ||
        needed==0 || needed>64*1024*1024) return 17;
    void *out=malloc(needed);
    if (!out || !decode(handle,in,size,out,needed,&written) || written!=needed) return 18;
    if (!close(handle)) return 19;
    f=fopen("decoded.bin","wb");
    if (!f || fwrite(out,1,written,f)!=written || fclose(f)) return 20;
    free(in); free(out);
    printf("Cabinet original forwarding and LZMS decode passed: %llu bytes\n",
           (unsigned long long)written);
    return 0;
}
"""


def probe(proton: Path, bundle: Path, host: Path) -> dict:
    proton = proton.expanduser().resolve(strict=True)
    bundle = bundle.expanduser().absolute()
    host = host.expanduser().absolute()
    if any(p.is_symlink() for p in (bundle, *bundle.parents)):
        raise ValueError("Redirected compatibility bundle.")
    marker = check.checked(bundle, "linux-compatibility.json", maximum=262144)
    receipt = json.loads(marker.read_text())
    if receipt.get("status") != "compatibility_bundle_prepared" or receipt.get("proton") != str(proton):
        raise ValueError("Bundle does not match selected Proton.")
    original = proton.parent / "files/lib/wine/x86_64-windows/cabinet.dll"
    if check.digest(original) != cabinet.ORIGINAL_SHA:
        raise ValueError("Selected Proton Cabinet changed.")
    files = receipt.get("files", {})
    required = {"cabinet/" + name for name in ("cabinet.dll", "cabinet_original.dll",
                "amdnr_lzms.dll", "x86_64-windows/amdnr_lzms.dll",
                "x86_64-unix/amdnr_lzms.so", "native-libs/libwim.so.15")}
    if not isinstance(files, dict) or not required <= set(files):
        raise ValueError("Incomplete Cabinet bundle.")
    for name, digest in files.items():
        relative = Path(name)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("Unsafe receipt path.")
        check.checked(bundle, name, digest, maximum=1024*1024*1024)
    check.checked(host.parent, host.name, check.HOST, maximum=32*1024*1024)
    data = host.read_bytes()
    if hashlib.sha256(data).hexdigest() != check.HOST:
        raise ValueError("Original host changed during read.")
    lib = C.CDLL("libwim.so.15")
    lib.wimlib_create_decompressor.argtypes = [C.c_int,C.c_size_t,C.POINTER(C.c_void_p)]
    lib.wimlib_create_decompressor.restype = C.c_int
    lib.wimlib_decompress.argtypes = [C.c_void_p,C.c_size_t,C.c_void_p,C.c_size_t,C.c_void_p]
    lib.wimlib_decompress.restype = C.c_int
    lib.wimlib_free_decompressor.argtypes = [C.c_void_p]
    lib.wimlib_free_decompressor.restype = None
    offset = data.find(inventory.MAGIC)
    if offset < 0:
        raise ValueError("No reviewed LZMS object.")
    expected, end = inventory.decode(data, offset, lib)
    if not expected.startswith(b"\x7fELF"):
        raise ValueError("Expected decoded GPU ELF.")
    with tempfile.TemporaryDirectory(prefix="amdnr-lzms-smoke-") as temp:
        scratch = Path(temp)
        source = scratch / "lzms-smoke.c"
        exe = scratch / "lzms-smoke.exe"
        source.write_text(GUEST)
        subprocess.run(["x86_64-w64-mingw32-gcc", "-O2", str(source), "-o", str(exe)],
                       check=True, capture_output=True, text=True, timeout=90)
        proxy = bundle / "cabinet"
        for name in ("cabinet.dll", "cabinet_original.dll", "amdnr_lzms.dll"):
            shutil.copyfile(proxy / name, scratch / name)
        (scratch / "compressed.bin").write_bytes(data[offset:end])
        compat = scratch / "compatdata"
        compat.mkdir()
        env = os.environ.copy()
        for key in ("LD_PRELOAD", "WINEDLLOVERRIDES", "WINEDLLPATH", "WINEPREFIX"):
            env.pop(key, None)
        env.update({"HOME": str(scratch), "XDG_CACHE_HOME": str(scratch / "cache"),
                    "XDG_CONFIG_HOME": str(scratch / "config"),
                    "STEAM_COMPAT_DATA_PATH": str(compat),
                    "STEAM_COMPAT_CLIENT_INSTALL_PATH": str(Path.home() / ".steam/root"),
                    "WINEPREFIX": str(compat / "pfx"), "WINEARCH": "win64",
                    "SteamAppId": "0", "SteamGameId": "0",
                    "WINEDLLPATH": str(proxy),
                    "WINEDLLOVERRIDES": "cabinet_original=n,b;amdnr_lzms=b,n"})
        # Only the test EXE gets native Cabinet. Global override breaks helpers.
        reg = r"HKCU\Software\Wine\AppDefaults\lzms-smoke.exe\DllOverrides"
        subprocess.run([str(proton), "run", "reg.exe", "add", reg,
                        "/v", "cabinet", "/d", "native,builtin", "/f"],
                       cwd=scratch, env=env, check=True, capture_output=True,
                       text=True, timeout=180)
        result = subprocess.run([str(proton), "run", str(exe)], cwd=scratch,
                                env=env, capture_output=True, text=True, timeout=180)
        decoded = scratch / "decoded.bin"
        actual = decoded.read_bytes() if decoded.is_file() else b""
        passed = result.returncode == 0 and actual == expected
        return {"passed": passed, "status": "lzms_proton_passed" if passed else "lzms_proton_failed",
                "returncode": result.returncode, "compressed_bytes": end-offset,
                "decoded_bytes": len(actual), "expected_bytes": len(expected),
                "expected_sha256": hashlib.sha256(expected).hexdigest(),
                "actual_sha256": hashlib.sha256(actual).hexdigest(),
                "cabinet_forwarding_verified": passed, "byte_exact": passed,
                "temporary_prefix": True, "game_files_modified": False,
                "neuralhub_rendering_verified": False,
                "stdout": result.stdout[-2000:], "stderr": result.stderr[-3000:]}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--proton", type=Path, required=True)
    p.add_argument("--linux-bundle", type=Path, required=True)
    p.add_argument("--host", type=Path, required=True)
    a = p.parse_args()
    try:
        result = probe(a.proton, a.linux_bundle, a.host)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        result = {"passed": False, "error": str(error)}
        if isinstance(error, subprocess.CalledProcessError):
            result["stderr"] = error.stderr
    print(json.dumps(result, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
