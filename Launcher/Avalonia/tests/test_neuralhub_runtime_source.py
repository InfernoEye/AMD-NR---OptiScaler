"""Offline tests: user-owned NeuralHub host source staging is transactional."""
import json
import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import neuralhub_runtime_source as nh
import amdnr_launcher as launcher
import community_bridge as bridge


class NeuralHubSourceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.host = self.source / "neuralhub_host.dll"
        self.host.write_bytes(b"MZ" + b"owned-runtime-host" * 10)
        self.ffx = self.source / "ffx"
        self.ffx.mkdir()
        (self.ffx / "amd_fidelityfx_test.dll").write_bytes(b"MZ" + b"companion" * 10)
        patcher = patch.object(nh, "inspect_pe", return_value={
            "architecture": "x86_64", "import_dlls": ["amdhip64_7.dll", "amdxc64.dll"],
            "exports": ["NeuralHubCreate"]})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_inventory_is_read_only(self):
        result = nh.inventory(self.host)
        self.assertEqual(result["runtime"], "0.9.0")
        self.assertEqual(result["host_architecture"], "x86_64")
        self.assertEqual(result["host_imports"], ["amdhip64_7.dll", "amdxc64.dll"])
        self.assertEqual(len(result["companions"]), 1)
        self.assertFalse(result["installable"])
        self.assertFalse(result["runtime_version_verified"])
        self.assertFalse(result["publisher_signature_verified"])
        self.assertFalse(result["vendor_code_executed"])
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["source"])

    def test_prepare_creates_verified_private_cache_without_touching_source(self):
        old = self.host.read_bytes()
        destination = self.root / "private_cache"
        result = nh.prepare(self.host, destination)
        self.assertTrue(result["prepared"])
        self.assertFalse(result["installable"])
        staged = Path(result["location"])
        self.assertEqual((staged / "neuralhub_host.dll").read_bytes(), old)
        self.assertEqual((staged / "ffx/amd_fidelityfx_test.dll").read_bytes(),
                         (self.ffx / "amd_fidelityfx_test.dll").read_bytes())
        receipt = json.loads((staged / nh.RECEIPT).read_text())
        self.assertEqual(receipt["host_sha256"], nh._digest(staged / "neuralhub_host.dll"))
        self.assertFalse(receipt["installable"])
        self.assertEqual(self.host.read_bytes(), old)
        repeated = nh.prepare(self.host, destination)
        self.assertTrue(repeated["prepared"])
        self.assertTrue(repeated["reused"])
        self.assertEqual(repeated["location"], result["location"])
        # A modified staged file must not be trusted or overwritten.
        (staged / "neuralhub_host.dll").write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError, "modified or incomplete"):
            nh.prepare(self.host, destination)
        self.assertEqual((staged / "neuralhub_host.dll").read_bytes(), b"tampered")

    def test_cache_rejects_untracked_files(self):
        cache = self.root / "private_cache"
        result = nh.prepare(self.host, cache)
        staged = Path(result["location"])
        (staged / "unexpected.dll").write_bytes(b"not in manifest")
        with self.assertRaisesRegex(ValueError, "modified or incomplete"):
            nh.prepare(self.host, cache)
        self.assertTrue((staged / "unexpected.dll").exists())

    def test_rejects_symlink_host(self):
        link = self.root / "neuralhub_host.dll"
        link.symlink_to(self.host)
        with self.assertRaisesRegex(ValueError, "symlink"):
            nh.inventory(link)

    def test_rejects_symlink_companion_before_preparing(self):
        (self.ffx / "untrusted.dll").symlink_to(self.host)
        with self.assertRaisesRegex(ValueError, "symlink"):
            nh.prepare(self.host, self.root / "private_cache")
        self.assertFalse((self.root / "private_cache").exists())

    def test_launcher_cli_prepares_private_source_without_game_install(self):
        cache = self.root / "private_cache"
        with (patch.object(bridge, "cache_dir", return_value=cache),
              patch.object(sys, "argv",
                           ["amdnr_launcher", "--neuralhub-host-prepare", str(self.host)])):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(launcher.main(), 0)
        result = json.loads(output.getvalue())
        self.assertTrue(result["prepared"])
        self.assertFalse(result["installable"])
        self.assertTrue(Path(result["receipt"]).is_file())
        self.assertEqual(sorted(p.name for p in self.root.iterdir()),
                         ["private_cache", "source"])

    def test_launcher_cli_inventory_is_read_only(self):
        with patch.object(sys, "argv",
                          ["amdnr_launcher", "--neuralhub-host-inventory", str(self.host)]):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(launcher.main(), 0)
        self.assertEqual(json.loads(output.getvalue())["host_architecture"], "x86_64")
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["source"])

    def test_bad_pe_architecture_is_rejected(self):
        with patch.object(nh, "inspect_pe", return_value={
            "architecture": "x86", "import_dlls": [], "exports": []}):
            with self.assertRaisesRegex(ValueError, "64-bit"):
                nh.inventory(self.host)

    def test_stage_copy_failure_removes_partial_cache(self):
        cache = self.root / "cache"
        with patch.object(nh.shutil, "copyfileobj", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                nh.prepare(self.host, cache)
        self.assertEqual(list(cache.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
