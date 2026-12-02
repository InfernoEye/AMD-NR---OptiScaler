#!/usr/bin/env python3
"""Exercise combined Cabinet deployment and rollback in a newly created prefix.

The CLI cannot accept a real prefix. No game files or Steam options are edited.
"""
from __future__ import annotations

import argparse
import ctypes as C
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import neuralhub09_cabinet_transaction as files
from tools import neuralhub09_registry_transaction as registry
from tools import neuralhub09_lzms_inventory as inventory
from tools import neuralhub09_lzms_smoke as smoke
from tools import neuralhub09_r30_preflight as check
from tools.neuralhub_lzms import build_cabinet_proxy as cabinet


def progress(message):
    print(message, file=sys.stderr, flush=True)


def exercise(proton, bundle, host):
    proton = proton.expanduser().resolve(strict=True)
    bundle = bundle.expanduser().absolute()
    if proton.name != "proton" or not os.access(proton, os.X_OK):
        raise ValueError("Select executable Proton runner.")
    sources = files.sources_for(bundle)
    receipt = json.loads((bundle / "linux-compatibility.json").read_text())
    if receipt.get("proton") != str(proton):
        raise ValueError("Bundle was prepared for another Proton runner.")
    for name, digest in receipt["files"].items():
        relative = Path(name)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("Unsafe bundle path.")
        check.checked(bundle, name, digest, maximum=1024*1024*1024)
    original = proton.parent / "files/lib/wine/x86_64-windows/cabinet.dll"
    if files.digest(original) != cabinet.ORIGINAL_SHA:
        raise ValueError("Unreviewed Proton Cabinet.")
    host = host.expanduser().absolute()
    check.checked(host.parent, host.name, check.HOST, maximum=32*1024*1024)
    data = host.read_bytes()
    if hashlib.sha256(data).hexdigest() != check.HOST:
        raise ValueError("Host changed during read.")
    lib = C.CDLL("libwim.so.15")
    lib.wimlib_create_decompressor.argtypes = [C.c_int,C.c_size_t,C.POINTER(C.c_void_p)]
    lib.wimlib_create_decompressor.restype = C.c_int
    lib.wimlib_decompress.argtypes = [C.c_void_p,C.c_size_t,C.c_void_p,C.c_size_t,C.c_void_p]
    lib.wimlib_decompress.restype = C.c_int
    lib.wimlib_free_decompressor.argtypes = [C.c_void_p]
    lib.wimlib_free_decompressor.restype = None
    offset = data.find(inventory.MAGIC)
    if offset < 0:
        raise ValueError("No LZMS object.")
    expected, end = inventory.decode(data, offset, lib)
    if not expected.startswith(b"\x7fELF"):
        raise ValueError("Unexpected decoded object.")
    with tempfile.TemporaryDirectory(prefix="amdnr-prefix-integration-") as work:
        scratch = Path(work)
        progress("1/5 Initialize disposable Proton prefix")
        reg = registry.Registry(proton, scratch)
        # One seed operation initializes the prefix and establishes an unrelated value.
        reg.set("unrelated", "builtin")
        prefix = scratch / "compatdata/pfx"
        system = prefix / "drive_c/windows/system32"
        if any(p.is_symlink() for p in (system, system.parent, system.parent.parent, prefix)):
            raise ValueError("Unexpected redirected fixture directory.")
        if not system.is_dir():
            raise ValueError("Proton did not initialize system32.")
        # Reuse the tested file transaction on this internally created prefix,
        # without accepting an external prefix or constructing a fake original.
        tx = files.Fixture.__new__(files.Fixture)
        tx.root = scratch
        tx.system = system
        tx.target = system / "cabinet.dll"
        tx.journal = scratch / "cabinet-journal"
        tx.sources = sources
        before = {name: files.state(system / name) for name in files.NAMES}
        if before["cabinet.dll"].get("sha256") != cabinet.ORIGINAL_SHA:
            raise ValueError("Unexpected Cabinet in fresh prefix.")
        if any(before[name]["kind"] != "absent" for name in files.NAMES[1:]):
            raise ValueError("Unexpected existing Cabinet alias.")
        source = scratch / "prefix-smoke.c"
        exe = scratch / "amdnr-registry-test.exe"
        guest = smoke.GUEST.replace('LoadLibraryW(L"cabinet.dll")',
                                    r'LoadLibraryW(L"C:\\windows\\system32\\cabinet.dll")')
        if guest == smoke.GUEST:
            raise ValueError("Smoke guest load path not replaced.")
        source.write_text(guest)
        subprocess.run(["x86_64-w64-mingw32-gcc", "-O2", str(source), "-o", str(exe)],
                       check=True, capture_output=True, text=True, timeout=90)
        (scratch / "compressed.bin").write_bytes(data[offset:end])
        reg_journal = scratch / "registry-journal.json"
        before_value = reg.get(registry.VALUE)
        results = {}
        try:
            progress("2/5 Apply scoped registry override")
            registry.apply(reg, reg_journal)
            progress("3/5 Install Cabinet into disposable system32")
            tx.install()
            results["system32_deployment_verified"] = all(
                files.state(system / name)["sha256"] == files.digest(sources[name])
                and not (system / name).is_symlink() for name in files.NAMES)
            if not results["system32_deployment_verified"]:
                raise ValueError("Installed Cabinet verification failed.")
            progress("4/5 Execute explicit system32 Cabinet LZMS probe")
            env = dict(reg.env)
            env["WINEDLLPATH"] = str(bundle / "cabinet")
            env["WINEDLLOVERRIDES"] = "cabinet_original=n,b;amdnr_lzms=b,n"
            result = subprocess.run([str(proton), "run", str(exe)], cwd=scratch,
                                    env=env, capture_output=True, text=True, timeout=180)
            decoded = scratch / "decoded.bin"
            actual = decoded.read_bytes() if decoded.is_file() else b""
            results["system32_lzms_byte_exact"] = result.returncode == 0 and actual == expected
            if not results["system32_lzms_byte_exact"]:
                raise ValueError("System32 LZMS probe failed: " + json.dumps({
                    "returncode": result.returncode, "decoded_bytes": len(actual),
                    "stderr": result.stderr[-3000:]}))
        finally:
            progress("5/5 Restore Cabinet files and scoped registry value")
            if (tx.journal / "receipt.json").is_file():
                tx.rollback()
            if reg_journal.is_file():
                registry.restore(reg, reg_journal)
        results["original_files_restored"] = all(
            files.state(system / name) == before[name] for name in files.NAMES)
        results["registry_restored"] = reg.get(registry.VALUE) == before_value
        results["unrelated_registry_preserved"] = reg.get("unrelated") == "builtin"
        results["proton_original_unchanged"] = files.digest(original) == cabinet.ORIGINAL_SHA
        return {"passed": all(results.values()), "tests": results,
                "decoded_bytes": len(expected), "sha256": hashlib.sha256(expected).hexdigest(),
                "temporary_prefix": True, "real_prefix_modified": False,
                "game_files_modified": False, "install_ready": False,
                "rendering_verified": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--proton", type=Path, required=True)
    parser.add_argument("--linux-bundle", type=Path, required=True)
    parser.add_argument("--host", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = exercise(args.proton, args.linux_bundle, args.host)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        result = {"passed": False, "error": str(error)}
        if isinstance(error, subprocess.CalledProcessError):
            result["stderr"] = error.stderr
    print(json.dumps(result, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
