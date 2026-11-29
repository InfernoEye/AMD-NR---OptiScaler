"""The NeuralHub setup experiment never starts Proton without explicit consent."""
import importlib.util
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "tools/neuralhub09_proton_installer_smoke.py"
spec = importlib.util.spec_from_file_location("neuralhub09_proton_installer_smoke", SCRIPT)
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class InstallerSmokeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        home = Path(self.tmp.name)
        self.installer = home / "NeuralHub_v0.9.0_setup.exe"
        self.installer.write_bytes(b"MZ" + b"x" * 100)
        self.proton = home / "proton"
        self.proton.write_text("#!/bin/sh\n")
        self.proton.chmod(0o755)
        self.hash_patch = patch.object(
            probe, "LOCAL_TEST_SHA256", hashlib.sha256(self.installer.read_bytes()).hexdigest())
        self.root_patch = patch.object(probe.os, "geteuid", return_value=1000)
        self.hash_patch.start()
        self.root_patch.start()
        self.addCleanup(self.hash_patch.stop)
        self.addCleanup(self.root_patch.stop)

    def test_preview_never_calls_subprocess(self):
        with patch.object(probe.subprocess, "run") as process:
            result = probe.run_smoke(self.installer, self.proton)
            process.assert_not_called()
        self.assertEqual(result["status"], "dry_run")
        self.assertFalse(result["installer_executed"])

    def test_approval_is_required_before_proton_execution(self):
        with patch.object(probe.subprocess, "run") as process:
            with self.assertRaisesRegex(ValueError, "acknowledge-host-access"):
                probe.run_smoke(self.installer, self.proton, execute=True)
            process.assert_not_called()

    def test_unknown_installer_refused(self):
        self.installer.write_bytes(b"MZ" + b"other" * 30)
        with patch.object(probe.subprocess, "run") as process:
            with self.assertRaisesRegex(ValueError, "locally inventoried"):
                probe.run_smoke(self.installer, self.proton, execute=True,
                                acknowledge_host_access=True)
            process.assert_not_called()

    def test_wine_unimplemented_child_abort_overrides_parent_zero(self):
        classified = probe.classify_installer_logs(
            "", "wine: Call from 0x123 to unimplemented function cabinet.dll.CreateDecompressor, aborting", 0)
        self.assertEqual(classified["status"], "wine_unimplemented_api")
        self.assertFalse(classified["installer_completed"])
        self.assertIn("cabinet.dll.CreateDecompressor",
                      classified["missing_api_errors"][0])

    def test_nonzero_parent_exit_is_not_marked_success(self):
        classified = probe.classify_installer_logs("", "unknown error", 42)
        self.assertEqual(classified["status"], "installer_nonzero_exit")
        self.assertFalse(classified["installer_completed"])

    def test_explicit_run_uses_disposable_prefix_not_real_game(self):
        from subprocess import CompletedProcess
        def fake_run(command, **kwargs):
            self.assertEqual(command[1], "run")
            self.assertTrue(str(command[2]).endswith("NeuralHub_v0.9.0_setup.exe"))
            self.assertIn("neuralhub09-proton-", kwargs["env"]["STEAM_COMPAT_DATA_PATH"])
            self.assertIn("neuralhub09-proton-", kwargs["env"]["WINEPREFIX"])
            self.assertTrue(kwargs["cwd"].is_dir())
            return CompletedProcess(command, 0, stdout="", stderr="setup exited")
        with patch.object(probe.subprocess, "run", side_effect=fake_run) as process:
            result = probe.run_smoke(self.installer, self.proton, execute=True,
                                     acknowledge_host_access=True)
            process.assert_called_once()
        self.assertEqual(result["status"], "installer_exited")
        self.assertEqual(result["neuralhub_initialized"], "not_tested")
        self.assertFalse(result["persistent_install"])


if __name__ == "__main__":
    unittest.main()
