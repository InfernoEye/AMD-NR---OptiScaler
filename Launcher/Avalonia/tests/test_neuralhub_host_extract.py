"""Publisher-pinned, nonexecuting NeuralHub manager host extraction tests."""
import contextlib
import hashlib
import io
import json
import pathlib
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import neuralhub_host_extract as extractor
import neuralhub_runtime_source as hub
import amdnr_launcher as launcher
import community_bridge as bridge


def synthetic_host():
    data = bytearray(1536)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 0x3c, 0x80)
    data[0x40:0x40+len(extractor.DOS_MESSAGE)] = extractor.DOS_MESSAGE
    data[0x80:0x84] = bytes((80, 69, 0, 0))
    struct.pack_into("<H", data, 0x84, 0x8664)
    struct.pack_into("<H", data, 0x86, 1)
    struct.pack_into("<H", data, 0x94, 240)
    opt = 0x98
    struct.pack_into("<H", data, opt, 0x20b)
    struct.pack_into("<I", data, opt + 60, 0x200)
    struct.pack_into("<I", data, opt + 108, 16)
    struct.pack_into("<II", data, opt + 112, 0x1200, 0x80)
    section = opt + 240
    data[section:section+5] = b".text"
    struct.pack_into("<IIII", data, section+8, 0x400, 0x1000, 0x400, 0x200)
    struct.pack_into("<I", data, 0x400+24, 1)
    struct.pack_into("<I", data, 0x400+32, 0x1240)
    struct.pack_into("<I", data, 0x440, 0x1270)
    name = b"NeuralHub_HostStart\x00"
    data[0x470:0x470+len(name)] = name
    return bytes(data)


class NeuralHubHostExtractionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name)
        self.manager = b"manager-prefix" * 10 + synthetic_host()

    def test_launcher_offline_host_extract_action_does_not_execute_vendor(self):
        cache = self.root / "private_cache"
        canned = {"prepared": True, "installable": False,
                  "host_export_verified": True,
                  "vendor_code_executed": False, "game_files_modified": False}
        with (patch.object(bridge, "cache_dir", return_value=cache),
              patch.object(extractor, "prepare_official_embedded_host",
                           return_value=canned) as extracting,
              patch.object(sys, "argv",
                           ["amdnr_launcher", "--neuralhub-embedded-host-prepare"])):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(launcher.main(), 0)
        extracting.assert_called_once_with(cache)
        self.assertEqual(json.loads(output.getvalue())["installable"], False)

    def test_launcher_returns_structured_error_when_layout_differs(self):
        with (patch.object(extractor, "prepare_official_embedded_host",
                           side_effect=ValueError("manager layout changed")),
              patch.object(sys, "argv",
                           ["amdnr_launcher", "--neuralhub-embedded-host-prepare"])):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(launcher.main(), 1)
        result = json.loads(output.getvalue())
        self.assertIn("layout changed", result["error"])

    def test_find_real_embedded_pe_by_actual_export(self):
        path = extractor._find_embedded_host(self.manager, self.root)
        self.assertEqual(path.read_bytes(), synthetic_host())
        self.assertEqual(path.name, "candidate-140.dll")

    def test_empty_manager_is_not_treated_as_installed_host(self):
        with self.assertRaisesRegex(ValueError, "No verified embedded"):
            extractor._find_embedded_host(b"NOT A VALID MANAGER" * 100, self.root)

    def test_multiple_candidates_are_rejected(self):
        combined = self.manager + b"\x00" * 120 + synthetic_host()
        with self.assertRaisesRegex(ValueError, "More than one"):
            extractor._find_embedded_host(combined, self.root)

    def test_corrupt_export_name_is_not_accepted(self):
        fake = bytearray(synthetic_host())
        fake[0x470:0x470+len(b"NeuralHub_HostStart")] = b"N" * len(b"NeuralHub_HostStart")
        with self.assertRaisesRegex(ValueError, "No verified embedded"):
            extractor._find_embedded_host(b"manager-prefix" * 10 + bytes(fake), self.root)

    def test_bounded_pe_candidate_rejects_bad_section_extent(self):
        fake = bytearray(synthetic_host())
        struct.pack_into("<I", fake, 0x188+16, 0xffffffff)
        self.assertIsNone(extractor._embedded_pe_end(bytes(fake), 0))

    def test_modified_publisher_setup_never_enters_7z_or_pe_scan(self):
        setup = self.root / hub.SETUP_FILENAME
        payload = b"MZ" + b"spoof" * 50
        setup.write_bytes(payload)
        with (patch.object(hub, "fetch_official_setup", return_value=setup),
              patch.object(hub, "OFFICIAL_SETUP_SIZE", len(payload)),
              patch.object(hub, "OFFICIAL_SETUP_SHA256", "0" * 64),
              patch.object(extractor, "_manager_from_setup") as unpack):
            with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                extractor.prepare_official_embedded_host(self.root / "cache")
            unpack.assert_not_called()

    def test_rejects_symlinked_private_extraction_cache(self):
        linked = self.root / "untrusted-cache"
        linked.symlink_to(self.root, target_is_directory=True)
        with patch.object(hub, "fetch_official_setup") as download:
            with self.assertRaisesRegex(ValueError, "symlinked"):
                extractor.prepare_official_embedded_host(linked)
            download.assert_not_called()

    def test_official_installer_extracts_to_private_source_only(self):
        setup = self.root / hub.SETUP_FILENAME
        payload = b"MZ" + b"official-neuralhub-fixture" * 15
        setup.write_bytes(payload)
        setup_hash = hashlib.sha256(payload).hexdigest()
        with (patch.object(hub, "fetch_official_setup", return_value=setup),
              patch.object(hub, "OFFICIAL_SETUP_SIZE", len(payload)),
              patch.object(hub, "OFFICIAL_SETUP_SHA256", setup_hash),
              patch.object(extractor, "_manager_from_setup",
                           return_value=self.manager) as unpack):
            result = extractor.prepare_official_embedded_host(self.root / "cache")
        self.assertTrue(result["prepared"])
        self.assertTrue(result["host_export_verified"])
        self.assertTrue(result["original_setup_sha256_verified"])
        self.assertFalse(result["vendor_code_executed"])
        self.assertFalse(result["installable"])
        staged = pathlib.Path(result["location"])
        self.assertEqual((staged / "neuralhub_host.dll").read_bytes(), synthetic_host())
        self.assertFalse((self.root / "Game").exists())
        unpack.assert_called_once_with(setup)


if __name__ == "__main__":
    unittest.main()
