#!/usr/bin/env python3
"""Build a local experimental Cabinet forwarding proxy for the reviewed Wineland DLL.
Only writes to a new output directory; never modifies Proton or game files.
"""
import argparse
import hashlib
import pathlib
import shutil
import subprocess

ORIGINAL_SHA = "e616a81c14897f143b93ed39dbfdfd7282099d62c90ff2561acb779b6c54200e"
EXPORTS = {
    1: "GetDllVersion", 2: "DllGetVersion", 3: "Extract",
    4: "DeleteExtractedFiles", 10: "FCICreate", 11: "FCIAddFile",
    12: "FCIFlushFolder", 13: "FCIFlushCabinet", 14: "FCIDestroy",
    20: "FDICreate", 21: "FDIIsCabinet", 22: "FDICopy",
    23: "FDIDestroy", 24: "FDITruncateCabinet",
}
NEW = {40: "CreateDecompressor", 43: "Decompress", 45: "CloseDecompressor"}

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--original", required=True, type=pathlib.Path)
    p.add_argument("--bridge", required=True, type=pathlib.Path)
    p.add_argument("--output", required=True, type=pathlib.Path)
    a = p.parse_args()
    original = a.original.read_bytes()
    if hashlib.sha256(original).hexdigest() != ORIGINAL_SHA:
        raise SystemExit("Unreviewed Cabinet checksum; refusing to build")
    pe = a.bridge / "x86_64-windows/amdnr_lzms.dll"
    unix = a.bridge / "x86_64-unix/amdnr_lzms.so"
    if pe.read_bytes()[:2] != b"MZ" or unix.read_bytes()[:4] != b"\x7fELF":
        raise SystemExit("Missing or invalid bridge modules")
    out = a.output.resolve()
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    (out / "cabinet_original.dll").write_bytes(original)
    shutil.copy2(pe, out / pe.name)
    (out / "x86_64-windows").mkdir()
    (out / "x86_64-unix").mkdir()
    shutil.copy2(pe, out / "x86_64-windows" / pe.name)
    shutil.copy2(unix, out / "x86_64-unix" / unix.name)
    lines = ["LIBRARY cabinet", "EXPORTS"]
    lines += [f"    {name}=cabinet_original.{name} @{ordinal}" for ordinal,name in EXPORTS.items()]
    lines += [f"    {name}=amdnr_lzms.{name} @{ordinal}" for ordinal,name in NEW.items()]
    definition = out / "cabinet.def"
    definition.write_text("\n".join(lines)+"\n")
    subprocess.run(["x86_64-w64-mingw32-gcc", "-shared", str(definition),
                    "-o", str(out / "cabinet.dll")], check=True)
    subprocess.run(["objdump", "-p", str(out / "cabinet.dll")], check=True)
    print("Experimental proxy built:", out)
    print("Original exports:", len(EXPORTS), "added:", len(NEW))
    print("No game or Proton files modified.")

if __name__ == "__main__":
    main()
