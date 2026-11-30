"""Synthetic PE fixtures for the read-only NeuralHub host import inspector."""
import importlib.util
from pathlib import Path
import struct
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "tools/neuralhub_pe_imports.py"
spec = importlib.util.spec_from_file_location("neuralhub_pe_imports", SCRIPT)
pe_imports = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pe_imports)


def fixture(*, corrupt=False, exports=False, version=False):
    data = bytearray(2048)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 0x3c, 0x80)
    data[0x80:0x84] = bytes((80, 69, 0, 0))
    struct.pack_into("<H", data, 0x84, 0x8664)
    struct.pack_into("<H", data, 0x86, 1)
    struct.pack_into("<H", data, 0x94, 240)
    opt = 0x98
    struct.pack_into("<H", data, opt, 0x20b)
    struct.pack_into("<I", data, opt + 60, 0x200)
    struct.pack_into("<I", data, opt + 108, 16)
    struct.pack_into("<II", data, opt + 120, 0x1100, 40)
    section = opt + 240
    data[section:section+5] = b".text"
    struct.pack_into("<IIII", data, section+8, 0x400, 0x1000, 0x400, 0x200)
    # First IMAGE_IMPORT_DESCRIPTOR and zero terminator.
    struct.pack_into("<IIIII", data, 0x300, 0x11a0, 0, 0, 0x1180, 0x11a0)
    data[0x380:0x380+14] = b"amdhip64_7.dll"
    data[0x38e] = 0
    struct.pack_into("<Q", data, 0x3a0, 0x11c0 if not corrupt else 0xffffff)
    data[0x3c0:0x3c2] = bytes((0, 0))
    data[0x3c2:0x3c2+14] = b"hipMallocPitch"
    data[0x3d0] = 0
    if exports:
        struct.pack_into("<II", data, opt + 112, 0x1200, 0x80)
        struct.pack_into("<I", data, 0x400 + 24, 1)
        struct.pack_into("<I", data, 0x400 + 32, 0x1240)
        struct.pack_into("<I", data, 0x440, 0x1270)
        data[0x470:0x470 + 15] = b"NeuralHubCreate"
        data[0x47f] = 0
    if version:
        # VERSION resource (RT_VERSION=16) -> name -> language -> data.
        struct.pack_into("<II", data, opt + 128, 0x1300, 0x100)
        struct.pack_into("<H", data, 0x500 + 14, 1)
        struct.pack_into("<II", data, 0x500 + 16, 16, 0x80000020)
        struct.pack_into("<H", data, 0x520 + 14, 1)
        struct.pack_into("<II", data, 0x520 + 16, 1, 0x80000040)
        struct.pack_into("<H", data, 0x540 + 14, 1)
        struct.pack_into("<II", data, 0x540 + 16, 1033, 0x60)
        struct.pack_into("<IIII", data, 0x560, 0x1380, 64, 1200, 0)
        struct.pack_into("<IIII", data, 0x590, 0xFEEF04BD, 0x00010000,
                         (310 << 16) | 9, (16 << 16) | 0)
    return bytes(data)


class NeuralhubPeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.file = Path(self.tmp.name) / "neuralhub_host.dll"

    def test_reads_real_import_directory_without_executing_code(self):
        self.file.write_bytes(fixture())
        result = pe_imports.inspect_pe(self.file)
        self.assertEqual(result["architecture"], "x86_64")
        self.assertEqual(result["import_dlls"], ["amdhip64_7.dll"])
        self.assertEqual(result["imports"][0]["symbols"], ["hipMallocPitch"])
        self.assertEqual(result["import_count"], 1)
        self.assertFalse(result["executed"])
        self.assertFalse(result["game_files_modified"])

    def test_reads_nvidia_compatible_fixed_file_version_from_pe_resource(self):
        self.file.write_bytes(fixture(version=True))
        result = pe_imports.inspect_pe(self.file)
        self.assertEqual(result["file_version"], "310.9.16.0")
        self.assertFalse(result["executed"])

    def test_pe_without_version_resource_reports_unknown(self):
        self.file.write_bytes(fixture())
        self.assertIsNone(pe_imports.inspect_pe(self.file)["file_version"])

    def test_rejects_resource_directory_outside_image(self):
        payload = bytearray(fixture(version=True))
        struct.pack_into("<II", payload, 0x98 + 128, 0xFFFF0000, 0x100)
        self.file.write_bytes(payload)
        with self.assertRaises(pe_imports.PeFormatError):
            pe_imports.inspect_pe(self.file)

    def test_reads_bounded_named_exports(self):
        self.file.write_bytes(fixture(exports=True))
        result = pe_imports.inspect_pe(self.file)
        self.assertEqual(result["exports"], ["NeuralHubCreate"])

    def test_rejects_bad_rva(self):
        self.file.write_bytes(fixture(corrupt=True))
        with self.assertRaises(pe_imports.PeFormatError):
            pe_imports.inspect_pe(self.file)

    def test_rejects_missing_header(self):
        self.file.write_bytes(b"X" * 2048)
        with self.assertRaisesRegex(pe_imports.PeFormatError, "DOS header"):
            pe_imports.inspect_pe(self.file)

    def test_rejects_symlink(self):
        target = Path(self.tmp.name) / "actual.dll"
        target.write_bytes(fixture())
        self.file.symlink_to(target)
        with self.assertRaisesRegex(pe_imports.PeFormatError, "symlink"):
            pe_imports.inspect_pe(self.file)


if __name__ == "__main__":
    unittest.main()
