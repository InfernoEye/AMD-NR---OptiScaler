#!/usr/bin/env python3
"""Read-only, bounded PE import-table inspection for user-owned NeuralHub DLLs.

No Windows code is executed. Imports are evidence of *static* linkage only:
LoadLibrary/GetProcAddress users and delay imports may not appear here.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
import struct

MAX_PE_BYTES = 256 * 1024 * 1024
MAX_SECTIONS = 96
MAX_IMPORT_DLLS = 256
MAX_IMPORT_SYMBOLS = 4096
MAX_NAME = 256


class PeFormatError(ValueError):
    pass


def inspect_pe(path: Path) -> dict:
    path = Path(path).expanduser()
    if path.is_symlink() or not path.is_file():
        raise PeFormatError("Expected an existing regular PE file, not a symlink.")
    size = path.stat().st_size
    if not 256 <= size <= MAX_PE_BYTES:
        raise PeFormatError("PE file is outside the bounded inspection size.")
    with path.open("rb") as stream:
        def read(off: int, count: int) -> bytes:
            if off < 0 or count < 0 or off + count > size:
                raise PeFormatError("PE offset outside file.")
            stream.seek(off)
            data = stream.read(count)
            if len(data) != count:
                raise PeFormatError("Truncated PE file.")
            return data

        def u16(off: int) -> int:
            return struct.unpack("<H", read(off, 2))[0]

        def u32(off: int) -> int:
            return struct.unpack("<I", read(off, 4))[0]

        if read(0, 2) != b"MZ":
            raise PeFormatError("Missing DOS header.")
        pe = u32(0x3c)
        if pe < 64 or pe + 24 > min(size, 1024 * 1024) or read(pe, 4) != bytes((80, 69, 0, 0)):
            raise PeFormatError("Missing or invalid PE header.")
        sections = u16(pe + 6)
        optional_size = u16(pe + 20)
        if sections > MAX_SECTIONS or optional_size < 112 or pe + 24 + optional_size > size:
            raise PeFormatError("Invalid PE section count or optional header.")
        optional = pe + 24
        magic = u16(optional)
        if magic == 0x20b:
            thunk_size, ordinal_flag, directory_offset, directory_count = 8, 1 << 63, 112, 108
        elif magic == 0x10b:
            thunk_size, ordinal_flag, directory_offset, directory_count = 4, 1 << 31, 96, 92
        else:
            raise PeFormatError("Unsupported PE optional header.")
        if optional_size < directory_offset + 16:
            raise PeFormatError("Missing PE import directory.")
        num_directories = u32(optional + directory_count)
        if num_directories > 2 and optional_size < directory_offset + 24:
            raise PeFormatError("Truncated PE resource data directory.")
        export_rva = u32(optional + directory_offset) if num_directories > 0 else 0
        export_size = u32(optional + directory_offset + 4) if num_directories > 0 else 0
        import_rva = u32(optional + directory_offset + 8) if num_directories > 1 else 0
        import_size = u32(optional + directory_offset + 12) if num_directories > 1 else 0
        resource_rva = u32(optional + directory_offset + 16) if num_directories > 2 else 0
        resource_size = u32(optional + directory_offset + 20) if num_directories > 2 else 0
        section_table = optional + optional_size
        table = []
        for i in range(sections):
            entry = read(section_table + i * 40, 40)
            virtual_size, rva, raw_size, raw_offset = struct.unpack_from("<IIII", entry, 8)
            table.append((rva, max(virtual_size, raw_size), raw_offset, raw_size))
        headers_size = u32(optional + 60)

        def at_rva(rva: int, length: int) -> int:
            if rva < headers_size and rva + length <= headers_size:
                if rva + length > size:
                    raise PeFormatError("PE headers exceed file.")
                return rva
            for start, virtual_size, offset, raw_size in table:
                delta = rva - start
                if delta >= 0 and delta + length <= raw_size and delta + length <= virtual_size:
                    actual = offset + delta
                    if actual + length <= size:
                        return actual
            raise PeFormatError("PE import RVA is not backed by file bytes.")

        def name(rva: int) -> str:
            offset = at_rva(rva, 1)
            raw = bytearray()
            for i in range(MAX_NAME):
                value = read(offset + i, 1)[0]
                if not value:
                    try:
                        return raw.decode("ascii")
                    except UnicodeError as error:
                        raise PeFormatError("Non-ASCII PE import name.") from error
                if value < 32 or value > 126:
                    raise PeFormatError("Invalid PE import name.")
                raw.append(value)
            raise PeFormatError("Unterminated PE import name.")

        imports = []
        symbol_total = 0
        if import_rva and import_size:
            if import_size < 20:
                raise PeFormatError("Truncated import directory.")
            terminated = False
            for i in range(min(MAX_IMPORT_DLLS, import_size // 20)):
                desc = read(at_rva(import_rva + i * 20, 20), 20)
                original, timestamp, forward, dll_name, first = struct.unpack("<IIIII", desc)
                if not any((original, timestamp, forward, dll_name, first)):
                    terminated = True
                    break
                if not dll_name or not (original or first):
                    raise PeFormatError("Malformed PE import descriptor.")
                dll = name(dll_name)
                thunk_rva = original or first
                symbols = []
                found_end = False
                for index in range(MAX_IMPORT_SYMBOLS - symbol_total):
                    thunk = read(at_rva(thunk_rva + index * thunk_size, thunk_size), thunk_size)
                    value = int.from_bytes(thunk, "little")
                    if not value:
                        found_end = True
                        break
                    if value & ordinal_flag:
                        symbols.append("#" + str(value & 0xffff))
                    else:
                        symbols.append(name(value + 2))
                    symbol_total += 1
                if not found_end:
                    raise PeFormatError("PE import thunk table exceeds bounded limit.")
                imports.append({"dll": dll, "symbols": symbols})
            if not terminated:
                raise PeFormatError("PE import descriptors have no terminator.")

        exports = []
        if export_rva and export_size:
            if export_size < 40:
                raise PeFormatError("Truncated export directory.")
            export_dir = read(at_rva(export_rva, 40), 40)
            number_of_names = struct.unpack_from("<I", export_dir, 24)[0]
            names_rva = struct.unpack_from("<I", export_dir, 32)[0]
            if number_of_names > MAX_IMPORT_SYMBOLS:
                raise PeFormatError("PE export name count exceeds bounded limit.")
            for i in range(number_of_names):
                pointer = u32(at_rva(names_rva + i * 4, 4))
                exports.append(name(pointer))

        file_version = None
        if resource_rva and resource_size:
            # Traverse only RT_VERSION (16), an IMAGE_RESOURCE_DIRECTORY
            # tree of type/name/language, never load or execute vendor code.
            # A resource offset is relative to the root resource RVA.
            def resource_at(relative: int, length: int) -> int:
                if relative < 0 or length < 0 or relative + length > resource_size:
                    raise PeFormatError("PE resource entry exceeds its directory.")
                return at_rva(resource_rva + relative, length)

            def resource_entries(relative: int) -> list[tuple[int, int]]:
                info = read(resource_at(relative, 16), 16)
                named, indexed = struct.unpack_from("<HH", info, 12)
                if named + indexed > 128:
                    raise PeFormatError("PE resource entry count exceeds bounded limit.")
                return [
                    struct.unpack("<II", read(resource_at(relative + 16 + i * 8, 8), 8))
                    for i in range(named + indexed)
                ]

            roots = resource_entries(0)
            for identity, child in roots:
                if identity != 16 or not (child & 0x80000000):
                    continue
                names = resource_entries(child & 0x7fffffff)
                for _id, language_directory in names:
                    if not (language_directory & 0x80000000):
                        raise PeFormatError("Malformed PE VERSION name directory.")
                    languages = resource_entries(language_directory & 0x7fffffff)
                    for _lang, leaf in languages:
                        if leaf & 0x80000000:
                            raise PeFormatError("Malformed PE VERSION language entry.")
                        data_rva, data_size, _codepage, _reserved = struct.unpack(
                            "<IIII", read(resource_at(leaf, 16), 16))
                        if data_size < 24 or data_size > 64 * 1024:
                            raise PeFormatError("PE VERSION resource exceeds bounded size.")
                        version_data = read(at_rva(data_rva, data_size), data_size)
                        marker = bytes((0xbd, 0x04, 0xef, 0xfe))
                        offset = version_data.find(marker)
                        if offset < 0 or offset + 16 > len(version_data):
                            continue
                        signature, revision, major_minor, build_revision = struct.unpack_from(
                            "<IIII", version_data, offset)
                        if signature == 0xfeef04bd and revision == 0x00010000:
                            version_parts = (
                                major_minor >> 16, major_minor & 0xffff,
                                build_revision >> 16, build_revision & 0xffff)
                            file_version = ".".join(str(item) for item in version_parts)
                            break
                    if file_version is not None:
                        break
                if file_version is not None:
                    break

        sha = hashlib.sha256()
        stream.seek(0)
        while chunk := stream.read(1024 * 1024):
            sha.update(chunk)
    return {
        "path": str(path.resolve()), "sha256": sha.hexdigest(), "size_bytes": size,
        "architecture": "x86_64" if magic == 0x20b else "x86",
        "imports": imports, "import_dlls": [item["dll"] for item in imports],
        "exports": exports,
        "file_version": file_version,
        "import_count": symbol_total,
        "limitation": "Static PE imports only; dynamically resolved or delay-loaded APIs are not enumerated.",
        "executed": False, "game_files_modified": False,
    }
