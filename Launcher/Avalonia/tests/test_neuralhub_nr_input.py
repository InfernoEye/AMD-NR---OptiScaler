"""Local NVIDIA DLSS NR input staging; no proprietary model is bundled."""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import neuralhub_nr_input as nr
import amdnr_launcher as launcher
import community_bridge as bridge


class NeuralHubNrModelTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.game = self.root / "installed_game"
        self.game.mkdir()
        self.dll = self.game / "nvngx_dlssnr.dll"
        self.dll.write_bytes(b"MZ" + b"user-owned-neural-model" * 40)
        self.pe_patch = patch.object(nr, "inspect_pe", return_value={
            "architecture": "x86_64", "file_version": "310.9.16.0"})
        self.pe_patch.start()
        self.addCleanup(self.pe_patch.stop)

    def test_inventory_recognizes_cc_version_without_executing_or_modifying(self):
        content = self.dll.read_bytes()
        result = nr.inventory(self.dll)
        self.assertEqual(result["file_version"], "310.9.16.0")
        self.assertTrue(result["cc_model_eligible"])
        self.assertFalse(result["publisher_signature_verified"])
        self.assertFalse(result["model_imported_to_neuralhub"])
        self.assertFalse(result["installable"])
        self.assertFalse(result["code_executed"])
        self.assertEqual(self.dll.read_bytes(), content)

    def test_older_supported_version_is_ht_only(self):
        with patch.object(nr, "inspect_pe", return_value={
                "architecture": "x86_64", "file_version": "310.8.0.0"}):
            result = nr.inventory(self.dll)
        self.assertEqual(result["neuralhub_model"], "HT_only")
        self.assertFalse(result["cc_model_eligible"])

    def test_missing_unsupported_or_x86_version_fails_closed(self):
        for arch, version in (("x86", "310.9.16.0"),
                              ("x86_64", None),
                              ("x86_64", "310.7.99.0"),
                              ("x86_64", "bad.version"),
                              ("x86_64", "310.9.70000.0")):
            with self.subTest(arch=arch, version=version):
                with patch.object(nr, "inspect_pe", return_value={
                        "architecture": arch, "file_version": version}):
                    with self.assertRaises(ValueError):
                        nr.inventory(self.dll)

    def test_atomic_stage_is_idempotent_and_tamper_protected(self):
        data = self.dll.read_bytes()
        cache = self.root / "cache"
        result = nr.prepare(self.dll, cache)
        staged = Path(result["location"])
        self.assertTrue(result["prepared"])
        self.assertFalse(result["installable"])
        self.assertEqual((staged / nr.MODEL_NAME).read_bytes(), data)
        receipt = json.loads((staged / nr.RECEIPT).read_text())
        self.assertEqual(receipt["sha256"], nr._checksum(self.dll))
        repeated = nr.prepare(self.dll, cache)
        self.assertTrue(repeated["reused"])
        (staged / nr.MODEL_NAME).write_bytes(b"tamper")
        with self.assertRaisesRegex(ValueError, "modified"):
            nr.prepare(self.dll, cache)
        self.assertEqual(self.dll.read_bytes(), data)

    def test_symlinked_input_is_rejected(self):
        link = self.root / nr.MODEL_NAME
        link.symlink_to(self.dll)
        with self.assertRaisesRegex(ValueError, "regular"):
            nr.inventory(link)

    def test_auto_discovery_stages_highest_version_from_owned_steam_games(self):
        other = self.root / "second_owned_game"
        other.mkdir()
        (other / nr.MODEL_NAME).write_bytes(self.dll.read_bytes())
        version_by_source = {
            str(self.dll): "310.8.0.0",
            str(other / nr.MODEL_NAME): "310.9.16.0",
        }
        def inspect(path):
            return {"architecture": "x86_64",
                    "file_version": version_by_source[str(path)]}
        with (patch.object(launcher, "steam_games",
                           return_value=[("Old", self.game), ("New", other)]),
              patch.object(nr, "inspect_pe", side_effect=inspect)):
            result = nr.prepare_best_installed(self.root / "cache")
        self.assertTrue(result["prepared"])
        self.assertTrue(result["source_selected_automatically"])
        self.assertTrue(result["cc_model_eligible"])
        self.assertEqual(result["candidate_count"], 2)

    def test_library_discovery_skips_symlinked_game_candidates(self):
        outside = self.root / "external"
        outside.mkdir()
        (outside / nr.MODEL_NAME).write_bytes(self.dll.read_bytes())
        (self.game / "link").symlink_to(outside, target_is_directory=True)
        with patch.object(launcher, "steam_games",
                          return_value=[("Steam game", self.game)]):
            found = nr.find_in_installed_steam_games()
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["input"], str(self.dll))

    def test_auto_discovery_skips_large_asset_tree_and_finds_real_owned_dll(self):
        # A real Steam install may contain >100k assets before reaching DLLs.
        # Skipping irrelevant asset paths avoids the previous false failure.
        import os
        assets = self.game / "Content" / "Paks"
        assets.mkdir(parents=True)
        for i in range(120):
            (assets / f"asset-{i}.pak").touch()
        owner = self.game / "Engine" / "Binaries" / "ThirdParty" / "NVIDIA"
        owner.mkdir(parents=True)
        target = owner / nr.MODEL_NAME
        target.write_bytes(self.dll.read_bytes())
        with (patch.object(launcher, "steam_games",
                           return_value=[("Owned", self.game)]),
              patch.object(nr, "MAX_SCAN_ENTRIES", 10)):
            found = nr.find_in_installed_steam_games()
        self.assertEqual(len(found), 2)
        self.assertIn(str(target), {item["input"] for item in found})

    def test_auto_discovery_distinguishes_incomplete_scan_from_no_owned_model(self):
        self.dll.unlink()
        for i in range(20):
            (self.game / f"other-{i}.txt").touch()
        with (patch.object(launcher, "steam_games",
                           return_value=[("Owned", self.game)]),
              patch.object(nr, "MAX_SCAN_ENTRIES", 5)):
            with self.assertRaisesRegex(ValueError, "Search was incomplete"):
                nr.find_in_installed_steam_games()

    def test_no_model_found_preserves_games_and_no_cache_created(self):
        self.dll.unlink()
        cache = self.root / "cache"
        with patch.object(launcher, "steam_games",
                          return_value=[("Steam game", self.game)]):
            with self.assertRaisesRegex(ValueError, "No compatible"):
                nr.prepare_best_installed(cache)
        self.assertFalse(cache.exists())

    def test_launcher_local_model_preparation_never_installs_it(self):
        cache = self.root / "private_cache"
        with (patch.object(bridge, "cache_dir", return_value=cache),
              patch.object(sys, "argv",
                           ["amdnr_launcher", "--neuralhub-nr-local-prepare", str(self.dll)])):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(launcher.main(), 0)
        data = json.loads(output.getvalue())
        self.assertTrue(data["prepared"])
        self.assertTrue(data["cc_model_eligible"])
        self.assertFalse(data["installable"])
        self.assertEqual((Path(data["location"]) / nr.MODEL_NAME).read_bytes(),
                         self.dll.read_bytes())

    def test_launcher_auto_model_preparation_requires_no_manual_path(self):
        cache = self.root / "private_cache"
        with (patch.object(bridge, "cache_dir", return_value=cache),
              patch.object(launcher, "steam_games",
                           return_value=[("Owned", self.game)]),
              patch.object(sys, "argv", ["amdnr_launcher", "--neuralhub-nr-auto-prepare"])):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(launcher.main(), 0)
        data = json.loads(output.getvalue())
        self.assertTrue(data["source_selected_automatically"])
        self.assertFalse(data["installable"])


if __name__ == "__main__":
    unittest.main()
