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
        self.cabinet = self.home / "cabinet.dll"
        self.cabinet.write_bytes(b"MZ" + b"native-cabinet-data")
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

    def test_only_cloned_prefix_runs_patched_wine_and_cabinet_is_cleaned(self):
        calls = []
        def execute(cmd, env, cwd, log, timeout):
            calls.append((list(cmd), dict(env), cwd))
            self.assertEqual(env["WINEPREFIX"], str(runner.location() / "pfx"))
            self.assertNotEqual(env["WINEPREFIX"], str(self.src_prefix))
            self.assertIn("d3d11,dxgi,d3d10core=b", env["WINEDLLOVERRIDES"])
            self.assertIn("cabinet=n,b", env["WINEDLLOVERRIDES"])
            self.assertNotIn("STEAM_COMPAT_DATA_PATH", env)
            self.assertNotIn("WAYLAND_DISPLAY", env)
            self.assertTrue(Path(cwd / "cabinet.dll").is_file() or
                            cmd[1] == "winecfg")
            return {"status": "exited", "exit_code": 0, "output_tail": ""}
        report={"path":str(self.cabinet), "sha256":runner._digest(self.cabinet)}
        source_env=runner.lab._environment
        def env(root):
            value=source_env(root)
            value["DISPLAY"]=":4"
            value["WAYLAND_DISPLAY"]="wayland-0"
            return value
        with (patch.object(runner.lab, "_native_cabinet", return_value=report),
              patch.object(runner.lab, "_environment", side_effect=env),
              patch.object(runner, "_cmd", side_effect=execute)):
            result = runner.run(
                self.wine,self.cabinet,approved=True,
                acknowledge_host_access=True)
        self.assertEqual(result["status"],"dcomp_manager_exit_unverified")
        self.assertFalse(result["gui_window_verified"])
        self.assertFalse(result["vendor_model_import_verified"])
        self.assertEqual(calls[0][0][1:3],["winecfg","-v"])
        self.assertEqual(calls[0][0][-1],"win11")
        self.assertEqual(calls[1][0][1], str(Path(result["clone"]["manager"])))
        self.assertFalse((Path(result["clone"]["manager"]).parent / "cabinet.dll").exists())
        self.assertFalse((self.src_manager.parent / "cabinet.dll").exists())
        self.assertEqual(self.src_manager.read_bytes(), self.original)
        self.assertEqual(self.registry.read_text(encoding="utf-8").splitlines()[-1], '"Version"="win8"')

    def test_missing_webview_win8_override_refuses_vendor_launch(self):
        # If Wine refreshes the cloned Proton prefix and drops its WebView2
        # Win8 exception, do not misrepresent the intended Win11/Win8 split.
        self.registry.write_text(
            '[Software\\Wine\\AppDefaults\\msedgewebview2.exe]\\n'
            '"Version"="win11"\\n')
        report = {"path": str(self.cabinet), "sha256": runner._digest(self.cabinet)}
        source_env = runner.lab._environment
        def env(root):
            value = source_env(root)
            value["DISPLAY"] = ":4"
            return value
        calls = []
        def execute(cmd, environ, cwd, log, timeout):
            calls.append(cmd)
            return {"status": "exited", "exit_code": 0, "output_tail": ""}
        with (patch.object(runner.lab, "_native_cabinet", return_value=report),
              patch.object(runner.lab, "_environment", side_effect=env),
              patch.object(runner, "_cmd", side_effect=execute)):
            result = runner.run(
                self.wine, self.cabinet, approved=True,
                acknowledge_host_access=True)
        self.assertEqual(result["status"], "dcomp_webview_override_missing")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1], "winecfg")
        self.assertFalse((Path(runner.location() / "pfx") /
                          self.src_manager.relative_to(self.src_prefix).parent /
                          "cabinet.dll").exists())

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

    def test_missing_wow64_fails_before_launching_vendor_manager(self):
        report = {"path": str(self.cabinet), "sha256": runner._digest(self.cabinet)}
        source_env = runner.lab._environment
        def env(root):
            value = source_env(root)
            value["DISPLAY"] = ":4"
            return value
        calls = []
        def execute(cmd, environ, cwd, log, timeout):
            calls.append(cmd)
            return {"status": "missing_wow64_ntdll", "exit_code": 0,
                    "log": str(log), "output_tail": "syswow64 ntdll.dll c0000135"}
        with (patch.object(runner.lab, "_native_cabinet", return_value=report),
              patch.object(runner.lab, "_environment", side_effect=env),
              patch.object(runner, "_cmd", side_effect=execute)):
            result = runner.run(
                self.wine, self.cabinet, approved=True,
                acknowledge_host_access=True)
        self.assertEqual(result["status"], "dcomp_wine_missing_wow64")
        self.assertFalse(result["vendor_manager_started"])
        self.assertEqual(len(calls), 1)
        self.assertFalse((Path(runner.location() / "pfx") /
                          self.src_manager.relative_to(self.src_prefix).parent /
                          "cabinet.dll").exists())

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

    def test_requires_express_consent_before_any_wine_or_copy(self):
        with patch.object(runner, "prepare_clone") as copier, patch.object(runner, "_cmd") as wine:
            with self.assertRaisesRegex(ValueError, "approvals"):
                runner.run(self.wine,self.cabinet)
            copier.assert_not_called()
            wine.assert_not_called()

    def test_clone_does_not_overwrite_unmarked_folder(self):
        existing=runner.location()
        existing.mkdir(parents=True)
        (existing / "unrelated.txt").write_text("preserve")
        with self.assertRaisesRegex(ValueError,"Unmarked"):
            runner.prepare_clone()
        self.assertEqual((existing / "unrelated.txt").read_text(),"preserve")


if __name__=="__main__":
    unittest.main()
