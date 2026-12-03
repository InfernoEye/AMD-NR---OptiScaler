"""Independent DComp Wine runner regression tests (no vendor execution)."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "tools/neuralhub09_dcomp_wine_runner.py"
spec = importlib.util.spec_from_file_location("nh_dcomp", SCRIPT)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class DCompWineRunnerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.home_patch = patch.object(runner.Path, "home", return_value=self.home)
        self.home_patch.start()
        self.addCleanup(self.home_patch.stop)
        self.root_patch = patch.object(runner.os, "geteuid", return_value=1000)
        self.root_patch.start()
        self.addCleanup(self.root_patch.stop)
        self.source = runner.lab.lab_location()
        self.src_prefix = self.source / "compatdata/pfx"
        self.src_manager = self.src_prefix / "drive_c/users/steamuser/AppData/Local/Danielblnc/NeuralHub/neuralhub.exe"
        self.src_manager.parent.mkdir(parents=True)
        self.src_manager.write_bytes(b"MZ" + b"real-original-vendor-manager")
        self.registry = self.src_prefix / "user.reg"
        self.registry.write_text(
            '[Software\\Wine\\AppDefaults\\msedgewebview2.exe]\n'
            '"Version"="win8"\n', encoding="utf-8")
        (self.source / runner.lab.MARKER_NAME).write_text(json.dumps({
            "lab": runner.lab.LAB_NAME,
            "installer_sha256": runner.lab.KNOWN_LOCAL_SHA256,
            "proton": str(self.home / "some-proton"),
        }))
        self.wine = self.home / "wine"
        self.wine.write_bytes(b"\x7fELF" + b"fake wine")
        self.wine.chmod(0o755)
        self.original = self.src_manager.read_bytes()

    def test_clone_is_independent_and_marker_validated(self):
        prepared = runner.prepare_clone()
        clone = Path(prepared["prefix"])
        self.assertTrue(prepared["source_prefix_unmodified_by_clone"])
        manager = Path(prepared["manager"])
        self.assertEqual(manager.read_bytes(), self.original)
        manager.write_bytes(b"edited-on-clone")
        self.assertEqual(self.src_manager.read_bytes(), self.original)
        with self.assertRaisesRegex(ValueError, "modified"):
            runner.prepare_clone()

    def test_clone_reuse_does_not_repeat_copy(self):
        report = runner.prepare_clone()
        self.assertEqual(report["status"], "dcomp_clone_created")
        with patch.object(runner.shutil, "copytree") as copied:
            reused = runner.prepare_clone()
        self.assertEqual(reused["status"], "dcomp_clone_reused")
        copied.assert_not_called()

    def test_winecfg_syswow64_failure_detected_even_when_process_exits_zero(self):
        import subprocess
        log = self.home / "windows-version.log"
        def pretend_success(*args, **kwargs):
            kwargs["stdout"].write(
                'wine: failed to load L"\\\\??\\\\C:\\\\windows\\\\syswow64\\\\ntdll.dll" '
                'error c0000135\\n'
            )
            return subprocess.CompletedProcess(args[0], 0)
        with patch.object(runner.subprocess, "run", side_effect=pretend_success):
            report = runner._cmd([str(self.wine), "winecfg", "-v", "win11"],
                                 {}, self.home, log, 30)
        self.assertEqual(report["status"], "missing_wow64_ntdll")
        self.assertTrue(report["missing_wow64_ntdll"])
        self.assertEqual(report["exit_code"], 0)

    def test_inspect_clone_is_read_only_and_finds_vendor_logs(self):
        cloned = runner.prepare_clone()
        prefix = Path(cloned["prefix"])
        old = self.src_manager.parent / "logs/manager.log"
        old.parent.mkdir(parents=True, exist_ok=True)
        old.write_text("source vendor log unchanged")
        # A separate Wine can resolve a new Windows username.
        other = prefix / "drive_c/users/forgottensin/AppData/Local/Danielblnc/NeuralHub/logs/manager.log"
        other.parent.mkdir(parents=True)
        other.write_text("new Windows user: WebView2 failed")
        old_hash = runner._digest(self.src_manager)
        with patch.object(runner, "_cmd") as wine:
            result = runner.inspect_clone()
            wine.assert_not_called()
        self.assertEqual(result["status"], "dcomp_clone_read_only_diagnostics")
        self.assertFalse(result["wine_window_verified"])
        self.assertTrue(any("WebView2 failed" in x.get("vendor_manager_log_tail", "")
                            for x in result["vendor_logs_by_windows_user"]))
        self.assertEqual(runner._digest(self.src_manager), old_hash)
        self.assertEqual(old.read_text(), "source vendor log unchanged")

    def test_inspect_clone_refuses_unknown_directory_without_exec(self):
        root = runner.location()
        root.mkdir(parents=True)
        (root / "unrelated.txt").write_text("leave intact")
        with patch.object(runner, "_cmd") as wine:
            with self.assertRaisesRegex(ValueError, "Unmarked"):
                runner.inspect_clone()
            wine.assert_not_called()
        self.assertTrue((root / "unrelated.txt").exists())

    def test_retired_runner_cannot_execute_vendor(self):
        import sys
        with (patch.object(sys, "argv", ["dcomp-runner"]),
              patch.object(runner, "_cmd") as wine,
              patch.object(runner, "prepare_clone") as clone):
            with self.assertRaises(SystemExit) as result:
                runner.main()
            self.assertEqual(result.exception.code, 2)
            wine.assert_not_called()
            clone.assert_not_called()

    def test_clone_does_not_overwrite_unmarked_folder(self):
        existing=runner.location()
        existing.mkdir(parents=True)
        (existing / "unrelated.txt").write_text("preserve")
        with self.assertRaisesRegex(ValueError,"Unmarked"):
            runner.prepare_clone()
        self.assertEqual((existing / "unrelated.txt").read_text(),"preserve")


if __name__=="__main__":
    unittest.main()
