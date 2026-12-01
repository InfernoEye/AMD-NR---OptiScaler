#!/usr/bin/env python3
"""Check Wine cabinet.dll's Windows Compression API using disposable Proton.

Uses a small MinGW-built Windows PE rather than starting NeuralHub.
Default probes only export presence; --call-api explicitly invokes
CreateDecompressor in the disposable guest process. Wine stubs can abort.
Does not modify installed Proton, Steam settings, or game files.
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

PE_SOURCE = r'''
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdio.h>
#include <string.h>

/* The Windows Compression API is declared in compressapi.h, but use
   raw signatures to support older MinGW headers and avoid link imports. */
typedef BOOL (WINAPI *create_decompressor_fn)(
    DWORD algorithm, void *allocation_routines, void **handle);
typedef BOOL (WINAPI *close_decompressor_fn)(void *handle);

static void write_probe_marker(const char *text)
{
    /* Wine may detach a console application from captured stdout.
       A temporary file beside the guest executable is the primary
       outcome channel; it never touches a Steam or game directory. */
    HANDLE out = CreateFileA("cabinet-probe-result.txt", GENERIC_WRITE, 0,
                            NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (out != INVALID_HANDLE_VALUE) {
        DWORD written = 0;
        WriteFile(out, text, (DWORD)strlen(text), &written, NULL);
        CloseHandle(out);
    }
}

/* Genuine Windows Compression API buffer-mode round trip. A Wine stub that
   just memcpy's the input MUST fail the compressed-size check. */
typedef BOOL (WINAPI *create_compressor_fn)(DWORD, void *, void **);
typedef BOOL (WINAPI *compress_fn)(void *, const void *, SIZE_T,
                                   void *, SIZE_T, SIZE_T *);
typedef BOOL (WINAPI *decompress_fn)(void *, const void *, SIZE_T,
                                     void *, SIZE_T, SIZE_T *);
typedef BOOL (WINAPI *close_fn)(void *);

static int probe_real_roundtrip(HMODULE cabinet, create_decompressor_fn create,
                                close_decompressor_fn close_decompressor)
{
    create_compressor_fn create_compressor = (create_compressor_fn)
        GetProcAddress(cabinet, "CreateCompressor");
    compress_fn compress = (compress_fn)GetProcAddress(cabinet, "Compress");
    decompress_fn decompress = (decompress_fn)GetProcAddress(cabinet, "Decompress");
    close_fn close_compressor = (close_fn)GetProcAddress(cabinet, "CloseCompressor");
    if (!create_compressor || !compress || !decompress || !close_compressor ||
        !close_decompressor) {
        write_probe_marker("roundtrip_exports_missing");
        return 5;
    }
    void *compressor = NULL, *decompressor = NULL;
    unsigned char input[4096], compressed[8192], decoded[4096];
    SIZE_T compressed_size = 0, decoded_size = 0;
    for (unsigned i = 0; i < sizeof(input); ++i)
        input[i] = (unsigned char)('A' + (i % 4));
    memset(compressed, 0, sizeof(compressed));
    memset(decoded, 0, sizeof(decoded));
    write_probe_marker("roundtrip_begin");
    if (!create_compressor(2, NULL, &compressor) || !compressor) {
        write_probe_marker("roundtrip_create_compressor_failed");
        return 6;
    }
    if (!compress(compressor, input, sizeof(input), compressed,
                  sizeof(compressed), &compressed_size)) {
        write_probe_marker("roundtrip_compress_failed");
        close_compressor(compressor);
        return 7;
    }
    close_compressor(compressor);
    /* A meaningful compression implementation must produce fewer bytes
       than the highly repetitive source. Stub memcpy cannot pass. */
    if (!compressed_size || compressed_size >= sizeof(input)) {
        write_probe_marker("roundtrip_stub_or_no_compression");
        return 8;
    }
    if (!create(2, NULL, &decompressor) || !decompressor) {
        write_probe_marker("roundtrip_create_decompressor_failed");
        return 9;
    }
    if (!decompress(decompressor, compressed, compressed_size,
                    decoded, sizeof(decoded), &decoded_size)) {
        write_probe_marker("roundtrip_decompress_failed");
        close_decompressor(decompressor);
        return 10;
    }
    close_decompressor(decompressor);
    if (decoded_size != sizeof(input) || memcmp(input, decoded, sizeof(input))) {
        write_probe_marker("roundtrip_bytes_mismatch");
        return 11;
    }
    write_probe_marker("roundtrip_verified");
    return 0;
}

int main(int argc, char **argv)
{
    HMODULE cabinet = LoadLibraryA("cabinet.dll");
    if (!cabinet) {
        write_probe_marker("load_failed");
        printf("CABINET_PROBE: load_failed error=%lu\n", GetLastError());
        return 2;
    }
    create_decompressor_fn create = (create_decompressor_fn)
        GetProcAddress(cabinet, "CreateDecompressor");
    close_decompressor_fn close_fn = (close_decompressor_fn)
        GetProcAddress(cabinet, "CloseDecompressor");
    printf("CABINET_PROBE: loaded create_export=%d close_export=%d\n",
           create != NULL, close_fn != NULL);
    fflush(stdout);
    write_probe_marker(create ? "create_export_present" : "create_export_missing");
    if (!create)
        return 3;
    if (argc > 1 && strcmp(argv[1], "--roundtrip") == 0)
        return probe_real_roundtrip(cabinet, create, close_fn);
    if (argc > 1 && strcmp(argv[1], "--call-api") == 0) {
        /* MSZIP is 2. This deliberately does not process input or
           write files. An unimplemented Wine stub may terminate process. */
        void *handle = NULL;
        SetLastError(0);
        printf("CABINET_PROBE: calling CreateDecompressor\n");
        fflush(stdout);
        write_probe_marker("calling_create_decompressor");
        BOOL ok = create(2, NULL, &handle);
        printf("CABINET_PROBE: CreateDecompressor returned=%d last_error=%lu handle=%p\n",
               ok, GetLastError(), handle);
        fflush(stdout);
        write_probe_marker(ok ? "create_decompressor_call_passed" :
                           "create_decompressor_call_failed");
        if (ok && handle && close_fn)
            close_fn(handle);
        return ok ? 0 : 4;
    }
    return 0;
}
'''


def evaluate(stdout: str, stderr: str, returncode: int, call_api: bool,
             stage: str | None = None, roundtrip: bool = False) -> dict:
    combined = stdout + "\n" + stderr
    missing_api = [line.strip()[:500] for line in combined.splitlines()
                   if "unimplemented function" in line.casefold()]
    if missing_api:
        status = "wine_unimplemented_api"
    elif roundtrip and stage == "roundtrip_verified" and returncode == 0:
        status = "roundtrip_verified"
    elif roundtrip and stage and stage.startswith("roundtrip_"):
        status = stage
    elif stage == "load_failed" or "CABINET_PROBE: load_failed" in stdout:
        status = "cabinet_load_failed"
    elif (stage == "create_export_missing" or "create_export=0" in stdout
          or (stage is None and returncode == 3)):
        status = "create_export_missing"
    elif stage == "create_decompressor_call_passed" and returncode == 0:
        status = "create_decompressor_call_passed"
    elif stage == "create_decompressor_call_failed":
        status = "create_decompressor_call_failed"
    elif (stage == "calling_create_decompressor" and call_api):
        status = "call_inconclusive"
    elif (stage == "create_export_present" and not call_api and returncode == 0):
        status = "create_export_present_not_invoked"
    elif "create_export=1" not in stdout:
        status = "no_probe_result"
    elif call_api and "CABINET_PROBE: CreateDecompressor returned=1" in stdout and returncode == 0:
        status = "create_decompressor_call_passed"
    elif call_api and "CABINET_PROBE: CreateDecompressor returned=0" in stdout:
        status = "create_decompressor_call_failed"
    elif call_api:
        status = "call_inconclusive"
    elif returncode == 0:
        status = "create_export_present_not_invoked"
    else:
        status = "probe_failed"
    return {
        "status": status, "passed": (status == "roundtrip_verified" if roundtrip else
                                  status == "create_decompressor_call_passed" if call_api
                                  else status == "create_export_present_not_invoked"),
        "returncode": returncode, "call_api_requested": call_api,
        "roundtrip_requested": roundtrip,
        "guest_stage": stage,
        "unimplemented_api_lines": missing_api[:12],
        "stdout_tail": stdout[-2500:], "stderr_tail": stderr[-3500:],
        "scope": "Only Windows cabinet Compression API availability; no NeuralHub execution",
    }


def probe(proton: Path, *, compiler: str = "winegcc", call_api: bool = False,
          roundtrip: bool = False, timeout: int = 120) -> dict:
    if call_api and roundtrip:
        raise ValueError("Choose only one of --call-api and --roundtrip.")
    if not 15 <= timeout <= 600:
        raise ValueError("Timeout must be between 15 and 600 seconds.")
    proton = proton.expanduser().resolve(strict=True)
    if not (proton.is_file() and proton.name == "proton"
            and os.access(proton, os.X_OK)):
        raise ValueError("Choose an executable Proton launcher named proton.")
    if not shutil.which(compiler):
        raise ValueError("winegcc compiler required.")
    with tempfile.TemporaryDirectory(prefix="amdnr-cabinet-probe-") as work:
        scratch = Path(work)
        source = scratch / "cabinet_probe.c"
        exe = scratch / "cabinet_probe.exe"
        source.write_text(PE_SOURCE, encoding="utf-8")
        build = subprocess.run(
            [compiler, "-b", "x86_64-w64-mingw32", "-m64", "-O2",
             str(source), "-o", str(exe)],
            cwd=scratch, capture_output=True, text=True, timeout=timeout)
        if build.returncode:
            raise ValueError("Windows PE compilation failed: " +
                             (build.stdout + "\n" + build.stderr)[-5000:])
        if not exe.is_file() or exe.open("rb").read(2) != b"MZ":
            raise ValueError("Compiler did not produce an x64 PE file.")
        compat = scratch / "compatdata"
        compat.mkdir(mode=0o700)
        env = os.environ.copy()
        env.update({
            "STEAM_COMPAT_DATA_PATH": str(compat),
            "STEAM_COMPAT_CLIENT_INSTALL_PATH": str(Path.home() / ".steam/root"),
            "WINEPREFIX": str(compat / "pfx"),
            "WINEARCH": "win64",
            "SteamAppId": "0", "SteamGameId": "0",
            "HOME": str(scratch),
            "XDG_CACHE_HOME": str(scratch / "cache"),
            "XDG_CONFIG_HOME": str(scratch / "config"),
            "WINEDEBUG": "-all,+loaddll",
        })
        command = [str(proton), "run", str(exe)]
        if call_api:
            command.append("--call-api")
        elif roundtrip:
            command.append("--roundtrip")
        result = subprocess.run(
            command, cwd=scratch, env=env, capture_output=True,
            text=True, errors="replace", timeout=timeout)
        stage_file = scratch / "cabinet-probe-result.txt"
        stage = (stage_file.read_text(encoding="utf-8").strip()[:100]
                 if stage_file.is_file() and not stage_file.is_symlink() else None)
        return {
            **evaluate(result.stdout, result.stderr, result.returncode, call_api, stage, roundtrip),
            "temporary_prefix": True, "game_files_modified": False,
            "installed_proton_modified": False, "native_override_requested": False,
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--proton", required=True, type=Path)
    parser.add_argument("--compiler", default="winegcc")
    parser.add_argument("--call-api", action="store_true",
                        help="Actually invoke CreateDecompressor (may hit aborting Wine stub)")
    parser.add_argument("--roundtrip", action="store_true",
                        help="Verify actual 4-KiB compress+decompress data integrity (rejects Wine copy stubs)")
    parser.add_argument("--timeout", type=int, default=120)
    args = parser.parse_args()
    try:
        report = probe(args.proton, compiler=args.compiler, call_api=args.call_api,
                       roundtrip=args.roundtrip, timeout=args.timeout)
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        print(json.dumps({"status": "preflight_error", "error": str(exc)}))
        return 1
    print(json.dumps(report, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
