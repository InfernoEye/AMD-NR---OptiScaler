#!/usr/bin/env python3
"""Read-only bounded HIP offload-bundle inventory for a user-owned NeuralHub host.

Clang HIP fat binaries are stored in the host's .hip_fat PE section. This
tool reports target IDs and hashes of code objects without executing vendor
code, writing extracted objects, or treating their presence as a GPU pass.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
import struct
from tools.hip_gpu_arch import validate_arch

MAGIC = b"__CLANG_OFFLOAD_BUNDLE__"
MAX_HOST = 256 * 1024 * 1024
MAX_BUNDLES = 32
MAX_OBJECTS = 256
MAX_ID = 160
MAX_SECTION = 160 * 1024 * 1024


class BundleFormatError(ValueError):
    pass


def inspect_offload_bundles(section: bytes) -> dict:
    if len(section) > MAX_SECTION:
        raise BundleFormatError("HIP fat section exceeds inventory limit.")
    items = []
    position = 0
    bundles = 0
    while True:
        base = section.find(MAGIC, position)
        if base < 0:
            break
        position = base + len(MAGIC)
        bundles += 1
        if bundles > MAX_BUNDLES:
            raise BundleFormatError("Too many HIP clang bundles.")
        if base + len(MAGIC) + 8 > len(section):
            raise BundleFormatError("Truncated HIP offload bundle count.")
        count = struct.unpack_from("<Q", section, base + len(MAGIC))[0]
        if count > MAX_OBJECTS or count + len(items) > MAX_OBJECTS:
            raise BundleFormatError("Too many HIP code objects.")
        cursor = base + len(MAGIC) + 8
        entries = []
        for _ in range(count):
            if cursor + 24 > len(section):
                raise BundleFormatError("Truncated HIP code object header.")
            offset, length, id_length = struct.unpack_from("<QQQ", section, cursor)
            cursor += 24
            if id_length < 1 or id_length > MAX_ID or cursor + id_length > len(section):
                raise BundleFormatError("Invalid HIP code-object target identifier.")
            try:
                target = section[cursor:cursor + id_length].decode("ascii")
            except UnicodeError as error:
                raise BundleFormatError("Non-ASCII HIP code-object target.") from error
            cursor += id_length
            if not all(32 <= ord(ch) < 127 for ch in target):
                raise BundleFormatError("Invalid HIP code-object target bytes.")
            if length:
                if offset < 0 or length > MAX_SECTION or base + offset + length > len(section):
                    raise BundleFormatError("HIP code-object payload exceeds fat section.")
                data = section[base + offset:base + offset + length]
                if not data.startswith(b"\x7fELF"):
                    raise BundleFormatError("HIP code-object payload is not ELF.")
                isa_name = target.split("--")[-1].split(":")[0]
                try:
                    arch = validate_arch(isa_name)
                except ValueError:
                    arch = None
                entries.append({"target": target, "arch": arch,
                                "size_bytes": length,
                                "sha256": hashlib.sha256(data).hexdigest(),
                                "gfx1030": arch == "gfx1030"})
        items.extend(entries)
    return {
        "fat_bundles": bundles,
        "code_objects": items,
        "gpu_targets": sorted({item["arch"] for item in items if item["arch"]}),
        "gfx1030_code_object_count": sum(1 for item in items if item["gfx1030"]),
        "gfx1030_code_object_present": any(item["gfx1030"] for item in items),
        "code_executed": False, "gpu_execution_verified": False,
    }


def inspect_host(path: Path) -> dict:
    host = Path(path).expanduser().absolute()
    if (host.is_symlink() or not host.is_file() or
            not 256 <= host.stat().st_size <= MAX_HOST):
        raise BundleFormatError("Expected a bounded, regular user-owned NeuralHub host.")
    with host.open("rb") as stream:
        if stream.read(2) != b"MZ":
            raise BundleFormatError("NeuralHub host is not a PE file.")
        stream.seek(0x3c)
        pe = struct.unpack("<I", stream.read(4))[0]
        if pe < 64 or pe > 1024 * 1024 or pe + 24 > host.stat().st_size:
            raise BundleFormatError("Invalid host PE header.")
        stream.seek(pe)
        if stream.read(4) != b"PE\0\0":
            raise BundleFormatError("Missing host PE signature.")
        coff = stream.read(20)
        count = struct.unpack_from("<H", coff, 2)[0]
        optional = struct.unpack_from("<H", coff, 16)[0]
        if not 1 <= count <= 96 or not 112 <= optional <= 1024:
            raise BundleFormatError("Invalid host section header count.")
        header = pe + 24 + optional
        if header + count * 40 > host.stat().st_size:
            raise BundleFormatError("Host PE section table is truncated.")
        matches = []
        for i in range(count):
            stream.seek(header + i * 40)
            record = stream.read(40)
            name = record[:8].rstrip(b"\0")
            if name == b".hip_fat":
                size, offset = struct.unpack_from("<II", record, 16)
                if size > MAX_SECTION or offset + size > host.stat().st_size:
                    raise BundleFormatError("HIP fat section has an invalid disk extent.")
                matches.append((offset, size))
        if len(matches) > 1:
            raise BundleFormatError("Ambiguous duplicate HIP fat sections.")
        if not matches:
            return {"hip_fat_present": False, "gfx1030_code_object_present": False,
                    "gfx1030_code_object_count": 0, "code_objects": [],
                    "gpu_targets": [], "gpu_execution_verified": False, "code_executed": False}
        offset, size = matches[0]
        stream.seek(offset)
        section = stream.read(size)
        report = inspect_offload_bundles(section)
        return {"hip_fat_present": True, **report}
