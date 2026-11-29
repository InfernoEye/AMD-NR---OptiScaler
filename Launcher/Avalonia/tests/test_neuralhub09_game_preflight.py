"""Safety regression checks for NeuralHub 0.9 read-only game preflight."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "tools/neuralhub09_game_preflight.py"
spec = importlib.util.spec_from_file_location("neuralhub09_game_preflight", SCRIPT)
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class NeuralHub09GamePreflightTests(unittest.TestCase):
    def test_existing_community_game_is_not_mistaken_for_installed_09(self):
        with tempfile.TemporaryDirectory() as work:
            exe = Path(work) / "Game.exe"
            exe.write_bytes(b"MZguest")
            (Path(work) / "winmm.dll").write_bytes(b"MZold")
            installed = {"installed": True, "status": "needs_attention",
                         "record_kind": "community_bridge", "installed_runtime": "0.6.0",
                         "modified": 1, "modified_paths": ["OptiScaler.ini"]}
            bridge = {"prepared": True, "experimental_hip7": True,
                      "prepared_package": "/cache/experimental-lmxxf"}
            with (patch.object(probe.amdnr_launcher, "installation_report",
                               return_value=installed),
                  patch.object(probe.community_bridge, "status",
                               return_value=bridge)):
                report = probe.assess(exe)
            self.assertEqual(report["status"], "blocked_for_automatic_install")
            self.assertEqual(report["runtime_target"], "0.9.0")
            self.assertEqual(report["existing_install"]["installed_runtime"], "0.6.0")
            self.assertTrue(report["bridge_package_prepared"])
            self.assertIn("winmm.dll", report["current_game_hooks"])
            self.assertEqual(report["bridge_selected_runtime"], "lmxxf (not NeuralHub 0.9)")
            self.assertTrue(report["read_only"])
            self.assertFalse(report["game_files_modified"])
            self.assertFalse(report["steam_modified"])

    def test_local_installer_header_and_checksum_never_verify_provenance(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "NeuralHub_v0.9.0_setup.exe"
            path.write_bytes(b"MZ" + b"x" * 100)
            result = probe._installer_inventory(path)
            self.assertTrue(result["provided"])
            self.assertFalse(result["trusted"])
            self.assertEqual(len(result["sha256"]), 64)

    def test_rejects_non_pe_installer(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "untrusted.exe"
            path.write_bytes(b"x" * 102)
            with self.assertRaisesRegex(ValueError, "PE-format"):
                probe._installer_inventory(path)

    def test_invalid_game_executable_is_rejected_without_game_access(self):
        with tempfile.TemporaryDirectory() as work:
            exe = Path(work) / "missing.exe"
            with patch.object(probe.amdnr_launcher, "installation_report") as report:
                with self.assertRaisesRegex(ValueError, "existing regular Windows"):
                    probe.assess(exe)
                report.assert_not_called()


if __name__ == "__main__":
    unittest.main()
