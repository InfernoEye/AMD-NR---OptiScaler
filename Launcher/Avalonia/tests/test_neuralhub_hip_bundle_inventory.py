"""Tests for static HIP code-object inventory, without any vendor execution."""
import hashlib
from pathlib import Path
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import neuralhub_hip_bundle_inventory as inv


def bundle(target="hip-amdgcn-amd-amdhsa--gfx1030", payload=b"\x7fELF" + b"code" * 20):
    target_id = target.encode("ascii")
    header_size = len(inv.MAGIC) + 8 + 24 + len(target_id)
    return (inv.MAGIC + struct.pack("<Q", 1) +
            struct.pack("<QQQ", header_size, len(payload), len(target_id)) +
            target_id + payload)


def host_with_section(section: bytes, *, section_name=b".hip_fat"):
    start, size, offset = 0x80, len(section), 0x400
    data = bytearray(offset + len(section))
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 0x3c, start)
    data[start:start+4] = b"PE\0\0"
    struct.pack_into("<H", data, start + 4, 0x8664)
    struct.pack_into("<H", data, start + 6, 1)
    struct.pack_into("<H", data, start + 20, 240)
    sect = start + 24 + 240
    data[sect:sect+len(section_name)] = section_name
    struct.pack_into("<IIII", data, sect + 8, size, 0x1000, size, offset)
    data[offset:] = section
    return bytes(data)


class NeuralHubHipInventoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.host = self.root / "neuralhub_host.dll"

    def test_reads_real_gfx1030_hip_bundle_and_hash_without_execution(self):
        payload = b"\x7fELF" + b"example-compute" * 13
        self.host.write_bytes(host_with_section(bundle(payload=payload)))
        report = inv.inspect_host(self.host)
        self.assertTrue(report["hip_fat_present"])
        self.assertTrue(report["gfx1030_code_object_present"])
        self.assertEqual(report["gfx1030_code_object_count"], 1)
        self.assertEqual(report["code_objects"][0]["sha256"], hashlib.sha256(payload).hexdigest())
        self.assertFalse(report["gpu_execution_verified"])
        self.assertFalse(report["code_executed"])

    def test_unsupported_target_cannot_masquerade_as_rx6900_xt(self):
        self.host.write_bytes(host_with_section(bundle("hip-amdgcn-amd-amdhsa--gfx1201")))
        result = inv.inspect_host(self.host)
        self.assertFalse(result["gfx1030_code_object_present"])

    def test_near_match_target_cannot_impersonate_rx6900_xt(self):
        for target in ("hip-amdgcn-amd-amdhsa--gfx10300",
                       "hip-amdgcn-amd-amdhsa--gfx1030spoof",
                       "hip-amdgcn-amd-amdhsa--gfx1100"):
            with self.subTest(target=target):
                report = inv.inspect_offload_bundles(bundle(target))
                self.assertFalse(report["gfx1030_code_object_present"])

    def test_no_hip_fat_is_not_equivalent_to_supported_gpu(self):
        self.host.write_bytes(host_with_section(b"other bytes", section_name=b".rdata"))
        result = inv.inspect_host(self.host)
        self.assertFalse(result["hip_fat_present"])
        self.assertFalse(result["gfx1030_code_object_present"])

    def test_truncated_elf_payload_is_rejected(self):
        bad = bundle(payload=b"not an ELF")
        with self.assertRaisesRegex(inv.BundleFormatError, "not ELF"):
            inv.inspect_offload_bundles(bad)

    def test_corrupt_count_cannot_trigger_unbounded_walk(self):
        data = bytearray(bundle())
        struct.pack_into("<Q", data, len(inv.MAGIC), 2**64 - 1)
        with self.assertRaisesRegex(inv.BundleFormatError, "Too many"):
            inv.inspect_offload_bundles(data)

    def test_invalid_payload_offset_fails_closed(self):
        data = bytearray(bundle())
        struct.pack_into("<Q", data, len(inv.MAGIC) + 8, 2**64 - 1)
        with self.assertRaisesRegex(inv.BundleFormatError, "payload exceeds"):
            inv.inspect_offload_bundles(data)

    def test_rejects_bad_hip_section_disk_extent(self):
        data = bytearray(host_with_section(bundle()))
        struct.pack_into("<I", data, 0x80 + 24 + 240 + 16, inv.MAX_SECTION + 1)
        self.host.write_bytes(data)
        with self.assertRaisesRegex(inv.BundleFormatError, "invalid disk extent"):
            inv.inspect_host(self.host)

    def test_short_pe_input_is_rejected_with_bounded_error(self):
        self.host.write_bytes(b"MZ" + b"x" * 10)
        with self.assertRaisesRegex(inv.BundleFormatError, "bounded"):
            inv.inspect_host(self.host)

    def test_symlinked_host_is_rejected(self):
        self.host.write_bytes(host_with_section(bundle()))
        link = self.root / "linked.dll"
        link.symlink_to(self.host)
        with self.assertRaisesRegex(inv.BundleFormatError, "regular"):
            inv.inspect_host(link)


if __name__ == "__main__":
    unittest.main()
