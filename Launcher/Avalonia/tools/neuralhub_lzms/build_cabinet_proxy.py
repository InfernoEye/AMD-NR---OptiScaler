#!/usr/bin/env python3
"""Build a local experimental Cabinet forwarding proxy for the reviewed Wineland DLL.
Only writes to a new output directory; never modifies Proton or game files.
"""
import argparse
import hashlib
import pathlib
import shutil
import subprocess
import re
import struct

ORIGINAL_SHA = "e616a81c14897f143b93ed39dbfdfd7282099d62c90ff2561acb779b6c54200e"
EXPORTS = {
    1: "GetDllVersion", 2: "DllGetVersion", 3: "Extract",
    4: "DeleteExtractedFiles", 10: "FCICreate", 11: "FCIAddFile",
    12: "FCIFlushFolder", 13: "FCIFlushCabinet", 14: "FCIDestroy",
    20: "FDICreate", 21: "FDIIsCabinet", 22: "FDICopy",
    23: "FDIDestroy", 24: "FDITruncateCabinet",
}
NEW = {40: "CreateDecompressor", 43: "Decompress", 45: "CloseDecompressor"}

def export_table(data):
    """Read the selected x64 Cabinet's named exports and real ordinals."""
    def read(offset, fmt):
        return struct.unpack_from("<"+fmt, data, offset)
    try:
        if len(data)>64*1024**2 or data[:2]!=b"MZ":
            raise ValueError("Invalid Cabinet PE file")
        pe, = read(60,"I")
        machine, count = read(pe+4,"HH")
        optional_size, = read(pe+20,"H")
        opt = pe+24
        if data[pe:pe+4]!=bytes((80, 69, 0, 0)) or machine!=0x8664 or read(opt,"H")[0]!=0x20b or not 1<=count<=96 or optional_size<120:
            raise ValueError("Cabinet must be an x64 PE")
        sections = [read(opt+optional_size+i*40+8,"IIII") for i in range(count)]
        def offset(rva, size=1):
            for _, start, raw_size, raw in sections:
                delta = rva-start
                if 0<=delta and delta+size<=raw_size and raw+delta+size<=len(data):
                    return raw+delta
            raise ValueError("Cabinet export RVA outside file")
        def string(rva):
            pos = offset(rva)
            end = data.find(bytes((0,)),pos,pos+512)
            if end<0:
                raise ValueError("Invalid Cabinet export name")
            return data[pos:end].decode("ascii")
        export_rva, export_size = read(opt+112,"II")
        if export_size<40:
            raise ValueError("Cabinet has no export directory")
        base, functions, names, addresses, pointers, ordinals = read(offset(export_rva,40)+16,"IIIIII")
        if not 0<functions<=4096 or not 0<names<=4096 or not 1<=base<=65535 or base+functions-1>65535:
            raise ValueError("Invalid Cabinet export count")
        table = {}
        for i in range(names):
            name = string(read(offset(pointers+4*i,4),"I")[0])
            index, = read(offset(ordinals+2*i,2),"H")
            if index>=functions or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*",name) or index+base in table:
                raise ValueError("Unsupported Cabinet export name or alias")
            address, = read(offset(addresses+4*index,4),"I")
            if not address:
                raise ValueError("Invalid Cabinet export address")
            if export_rva<=address<export_rva+export_size:
                forwarded = string(address).casefold()
                if forwarded.startswith(("cabinet_original.","amdnr_lzms.","cabinet.")):
                    raise ValueError("Selected Proton Cabinet is already a forwarding proxy")
            table[index+base] = name
        if any(read(offset(addresses+4*i,4),"I")[0] and i+base not in table for i in range(functions)):
            raise ValueError("Cabinet contains unnamed ordinal exports; cannot safely forward this format")
        if not {"FCICreate","FDICreate","FDICopy"} <= set(table.values()):
            raise ValueError("Cabinet lacks required FCI/FDI exports")
        return table
    except (struct.error, UnicodeError) as error:
        raise ValueError("Malformed Cabinet PE exports") from error


def forwarding_lines(exports):
    exports = dict(exports)
    for preferred,name in NEW.items():
        if name not in exports.values():
            ordinal = preferred
            while ordinal in exports:
                ordinal += 1
            if ordinal>65535:
                raise ValueError("No free Cabinet export ordinal")
            exports[ordinal] = name
    return [f"    {name}={'amdnr_lzms' if name in NEW.values() else 'cabinet_original'}.{name} @{ordinal}"
            for ordinal,name in sorted(exports.items())]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--original", required=True, type=pathlib.Path)
    p.add_argument("--bridge", required=True, type=pathlib.Path)
    p.add_argument("--output", required=True, type=pathlib.Path)
    a = p.parse_args()
    original = a.original.read_bytes()
    try:
        exports = export_table(original)
    except ValueError as error:
        raise SystemExit(str(error)) from error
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
    lines += forwarding_lines(exports)
    definition = out / "cabinet.def"
    definition.write_text("\n".join(lines)+"\n")
    subprocess.run(["x86_64-w64-mingw32-gcc", "-shared", str(definition),
                    "-o", str(out / "cabinet.dll")], check=True)
    subprocess.run(["objdump", "-p", str(out / "cabinet.dll")], check=True)
    print("Experimental proxy built:", out)
    print("Original exports:", len(exports), "LZMS exports:", len(NEW))
    print("No game or Proton files modified.")

if __name__ == "__main__":
    main()
