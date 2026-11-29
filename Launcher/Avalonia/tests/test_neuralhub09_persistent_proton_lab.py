"""Safety regressions for persistent original NeuralHub setup Proton lab."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "tools/neuralhub09_persistent_proton_lab.py"
spec = importlib.util.spec_from_file_location("neuralhub09_persistent_proton_lab", SCRIPT)
lab = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lab)


class PersistentNeuralHubLabTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.home_patch = patch.object(lab.Path, "home", return_value=self.home)
        self.home_patch.start()
        self.addCleanup(self.home_patch.stop)
        self.root_patch = patch.object(lab.os, "geteuid", return_value=1000)
        self.root_patch.start()
        self.addCleanup(self.root_patch.stop)
        self.installer = self.home / "NeuralHub_v0.9.0_setup.exe"
        self.installer.write_bytes(b"MZ" + b"x" * 100)
        self.proton = self.home / "proton"
        self.proton.write_text("#!/bin/sh\n")
        self.proton.chmod(0o755)
        self.sha_patch = patch.object(lab, "KNOWN_LOCAL_SHA256",
                                      lab.checksum(self.installer))
        self.sha_patch.start()
        self.addCleanup(self.sha_patch.stop)
        self.size_patch = patch.object(lab, "prepare", wraps=lab.prepare)

    def test_preview_instructions_scoped_to_webview_process(self):
        self.assertIn("msedgewebview2.exe", lab.WEBVIEW_REG_KEY)
        self.assertNotIn("NeuralHub.exe", lab.WEBVIEW_REG_KEY)
        env = lab._environment(self.home)
        self.assertIn(str(self.home), env["WINEPREFIX"])
        self.assertIn("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", env)

    def test_requires_exact_size_and_hash_before_copy(self):
        with patch.object(lab.shutil, "copy2") as copied:
            with self.assertRaisesRegex(ValueError, "expected existing regular setup"):
                lab.prepare(self.installer, self.proton)
            copied.assert_not_called()

    def test_does_not_run_on_existing_lab_without_valid_marker(self):
        root = lab.lab_location()
        root.mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "Missing or unsafe lab marker"):
            lab.prepare(self.installer, self.proton)

    def test_lab_inventory_does_not_modify_game(self):
        root = lab.lab_location()
        root.mkdir(parents=True)
        (root / "logs").mkdir()
        metadata = {
            "lab": lab.LAB_NAME, "proton": str(self.proton),
            "installer_sha256": lab.KNOWN_LOCAL_SHA256,
        }
        (root / lab.MARKER_NAME).write_text(json.dumps(metadata))
        drive = root / "compatdata" / "pfx" / "drive_c"
        install = drive / "users" / "steamuser" / "AppData" / "Local" / "Danielblnc" / "NeuralHub"
        install.mkdir(parents=True)
        (install / "settings.ini").write_text("[Compute]\nBackend=HIP\n")
        report = lab.inventory(root)
        self.assertEqual(report["status"], "lab_inventory")
        self.assertTrue(any("settings.ini" in p for p in report["installed_candidate_paths"]))
        self.assertFalse(report["game_files_modified_by_script"])
        self.assertEqual(report["installer_or_neuralhub_success"], "not_inferred")


if __name__ == "__main__":
    unittest.main()
