"""Offline checks for the experimental loader lifecycle; no vendor code executes."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import sys
import json

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import neuralhub09_game_loader as loader

class StandaloneLoaderTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.game = self.root / "game"
        self.game.mkdir()
        self.exe = self.game / "test.exe"
        self.exe.write_bytes(b"MZfixture")
        self.vendor = self.root / "vendor"
        self.vendor.mkdir()
        self.proxy = self.vendor / "version.dll"
        self.proxy.write_bytes(b"MZfixture proxy")
        self.ini = self.vendor / "neuralhub.ini"
        self.ini.write_text("[Test]\n", encoding="utf-8")
        self.bridge = self.root / "hip"
        self.bridge.mkdir()
        for name in ("amdhip64_7.dll", "amdhip64_7.so", "libamdnr_signal_guard.so"):
            (self.bridge / name).write_bytes(name.encode())
        self.report = {"ready": True, "binary_sha256": {
            item.name: loader.community.file_hash(item) for item in self.bridge.iterdir()}}
        self.upstream = self.root / "upstream"
        build = self.upstream / "linux/build"
        build.mkdir(parents=True)
        for name in ("d3d12.dll", "d3d12core.dll"):
            (build / name).write_bytes(b"MZ" + name.encode())

    def patches(self):
        from contextlib import ExitStack
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(loader, "inspect_pe", return_value={
            "architecture": "x86_64", "exports": ["GetFileVersionInfoW"]}))
        stack.enter_context(patch.object(loader.hip7, "status", return_value=self.report))
        stack.enter_context(patch.object(loader.hip7, "destination", return_value=self.bridge))
        stack.enter_context(patch.object(loader.community, "fetch_verified", return_value=self.root / "release"))
        stack.enter_context(patch.object(loader.community, "safe_extract", return_value=self.upstream))
        stack.enter_context(patch.object(loader.os, "geteuid", return_value=1000))

    def test_preview_does_not_create_game_files(self):
        self.patches()
        result = loader.install(self.exe, self.proxy, self.ini)
        self.assertEqual(result["status"], "preview")
        self.assertEqual(list(self.game.iterdir()), [self.exe])
        self.assertFalse(result["game_files_modified"])

    def test_existing_proxy_case_conflict_is_never_overwritten(self):
        self.patches()
        conflict = self.game / "VERSION.DLL"
        conflict.write_bytes(b"existing mod")
        with self.assertRaisesRegex(ValueError, "Existing hook"):
            loader.install(self.exe, self.proxy, approved=True)
        self.assertEqual(conflict.read_bytes(), b"existing mod")

    def test_install_verifies_and_removes_only_managed_files(self):
        self.patches()
        result = loader.install(self.exe, self.proxy, self.ini, approved=True)
        self.assertTrue(result["game_files_modified"])
        self.assertFalse(result["rendering_verified"])
        root, receipt = loader.verified_loader(self.exe)
        self.assertEqual(root, self.game)
        self.assertEqual(receipt["proxy"], "version.dll")
        unrelated = self.game / "other-mod.txt"
        unrelated.write_text("keep", encoding="utf-8")
        self.assertEqual(loader.remove(self.exe)["status"], "remove_preview")
        self.assertTrue((self.game / "version.dll").is_file())
        self.assertEqual(loader.remove(self.exe, approved=True)["status"], "removed")
        self.assertEqual(set(self.game.iterdir()), {self.exe, unrelated})

    def test_changed_file_blocks_removal_and_launch(self):
        self.patches()
        loader.install(self.exe, self.proxy, approved=True)
        installed = self.game / "version.dll"
        installed.write_bytes(b"changed by user")
        with self.assertRaisesRegex(ValueError, "changed"):
            loader.verified_loader(self.exe)
        with self.assertRaisesRegex(ValueError, "changed"):
            loader.remove(self.exe, approved=True)
        self.assertTrue((self.game / "d3d12.dll").exists())
        self.assertEqual(installed.read_bytes(), b"changed by user")

    def test_receipt_path_escape_rejected(self):
        self.patches()
        result = loader.install(self.exe, self.proxy, approved=True)
        marker = Path(result["receipt"])
        data = json.loads(marker.read_text())
        data["files"]["../outside"] = "0" * 64
        marker.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "Invalid"):
            loader.remove(self.exe, approved=True)

if __name__ == "__main__":
    unittest.main()
