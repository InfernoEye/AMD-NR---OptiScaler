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

    def test_game_drive_points_only_to_private_deployment_and_reuses_mapping(self):
        workspace = self.home / "vendor"
        root = workspace / lab.LAB_NAME
        dos = root / "compatdata/pfx/dosdevices"
        dos.mkdir(parents=True)
        target = workspace / "vendor-game" / "Game-Win64-Shipping.exe"
        target.parent.mkdir()
        target.write_bytes(b"fixture")
        live = workspace / "live-game"
        live.mkdir()
        (live / target.name).write_bytes(b"original")
        drive = dos / "g:"
        drive.symlink_to(live)
        self.assertEqual(lab.configure_game_drive(root, target), r"G:\Game-Win64-Shipping.exe")
        self.assertEqual(drive.resolve(), target.parent)
        self.assertEqual((drive / target.name).read_bytes(), b"fixture")
        fallback = dos.parent / "drive_c/AMDNR-Game"
        self.assertEqual(fallback.resolve(), target.parent)
        self.assertEqual((fallback / target.name).read_bytes(), b"fixture")
        self.assertEqual((live / target.name).read_bytes(), b"original")
        old = list(dos.glob(".amdnr-previous-g-*"))
        self.assertEqual(len(old), 1)
        self.assertEqual(old[0].resolve(), live)
        lab.configure_game_drive(root, target)
        self.assertEqual(list(dos.glob(".amdnr-previous-g-*")), old)

    def test_game_drive_probe_detects_missing_g_and_verified_c_fallback(self):
        workspace = self.home / "vendor"
        root = workspace / lab.LAB_NAME
        dos = root / "compatdata/pfx/dosdevices"
        dos.mkdir(parents=True)
        target = workspace / "vendor-game" / "Game.exe"
        target.parent.mkdir()
        target.write_bytes(b"fixture")
        lab.configure_game_drive(root, target)

        def probe(command, env, root, log, timeout):
            if log == "neuralhub-game-drive-g.log":
                (dos / "g:").unlink()
                return {"status": "exited", "returncode": 1, "output_tail": ""}
            return {"status": "exited", "returncode": 0, "output_tail": "Game.exe"}

        with patch.object(lab, "_run_logged", side_effect=probe):
            self.assertEqual(lab.verify_game_drive(self.proton, {}, root, target,
                                                  verb="runinprefix"),
                             {"g": False, "c": True})

    def test_import_drive_survives_proton_startup(self):
        workspace = self.home / "vendor"
        root = workspace / lab.LAB_NAME
        folder = workspace / "model-import"
        folder.mkdir(parents=True)
        (folder / "nvngx_dlssnr.dll").write_bytes(b"fixture")
        dos = root / "compatdata/pfx/dosdevices"
        dos.mkdir(parents=True)
        drive = dos / "s:"
        drive.symlink_to(folder)
        env = lab._isolated_environment(root)
        self.assertNotIn("PROTON_SET_GAME_DRIVE", env)
        lab.configure_import_drive(env, root, folder)

        def proton_start(command, child_env, child_root, log, timeout):
            # Emulate Proton's setup_game_dir_drive, including deleting
            # the manually created drive before the Windows command runs.
            drive.unlink(missing_ok=True)
            if child_env.get("PROTON_SET_GAME_DRIVE") == "1":
                library = child_env["STEAM_COMPAT_LIBRARY_PATHS"]
                if library in child_env["STEAM_COMPAT_INSTALL_PATH"]:
                    drive.symlink_to(library)
            self.assertEqual(command[:5], [str(self.proton), "run", "cmd.exe", "/d", "/c"])
            self.assertEqual(command[5], "dir")
            self.assertIn(r"S:\nvngx_dlssnr.dll", command[6])
            self.assertEqual(child_root, root)
            ok = (drive / "nvngx_dlssnr.dll").is_file()
            return {"status": "exited", "returncode": 0 if ok else 1,
                    "output_tail": "nvngx_dlssnr.dll" if ok else "",
                    "log": str(root / log)}

        with patch.object(lab, "_run_logged", side_effect=proton_start):
            lab.verify_import_drive(self.proton, env, root, folder)
            self.assertEqual(drive.resolve(), folder)
            # Merely creating S: without the environment is not sufficient.
            env.pop("PROTON_SET_GAME_DRIVE")
            with self.assertRaisesRegex(ValueError, "probe .* failed"):
                lab.verify_import_drive(self.proton, env, root, folder)
            self.assertFalse(drive.exists())

    def test_import_drive_falls_back_to_direct_prefix_then_normal_launch(self):
        workspace = self.home / "vendor"
        root = workspace / lab.LAB_NAME
        folder = workspace / "model-import"
        folder.mkdir(parents=True)
        dos = root / "compatdata/pfx/dosdevices"
        dos.mkdir(parents=True)
        env = lab._isolated_environment(root)
        lab.configure_import_drive(env, root, folder)
        self.assertEqual(env["STEAM_COMPAT_CONFIG"], "gamedrive")
        with patch.object(lab, "verify_import_drive", side_effect=[ValueError("normal failed"), {"returncode": 0}]) as probe:
            verb, result = lab.import_drive_launch_mode(self.proton, env, root, folder)
            self.assertEqual(verb, "runinprefix")
            self.assertEqual((dos/"s:").resolve(), folder)
            self.assertEqual(probe.call_args.kwargs["verb"], "runinprefix")
        with patch.object(lab, "verify_import_drive", side_effect=ValueError("unavailable")):
            self.assertEqual(lab.import_drive_launch_mode(self.proton, env, root, folder), ("run", None))

    def test_import_drive_rejects_unrelated_folder(self):
        workspace = self.home / "vendor"
        root = workspace / lab.LAB_NAME
        workspace.mkdir()
        with self.assertRaisesRegex(ValueError, "Invalid private"):
            lab.configure_import_drive({}, root, self.home)

    def test_manager_bundle_builds_once_and_verifies_on_reuse(self):
        from tools import neuralhub09_linux_prepare as linux
        from tools import neuralhub09_launch_options as launch
        libraries = self.home / "libraries"
        libraries.mkdir()
        hip = libraries / "libamdhip64.so.7.0"
        hip.write_bytes(b"test HIP")
        (libraries / "libamdhip64.so.7").symlink_to(hip)
        def build(proton, native_hip, output, *, approved):
            self.assertEqual(native_hip, hip)
            self.assertTrue(approved)
            output.mkdir(parents=True)
        with (patch.object(linux, "prepare", side_effect=build) as prepared,
              patch.object(launch, "verify") as verified):
            first = lab.prepare_manager_bundle(lab.lab_location(), self.proton,
                                               library_dirs=[libraries])
            second = lab.prepare_manager_bundle(lab.lab_location(), self.proton,
                                                library_dirs=[libraries])
            self.assertEqual(first, second)
            prepared.assert_called_once()
            self.assertEqual(verified.call_count, 2)
            verified.side_effect = ValueError("tampered bundle")
            with self.assertRaisesRegex(ValueError, "tampered"):
                lab.prepare_manager_bundle(lab.lab_location(), self.proton,
                                           library_dirs=[libraries])
            prepared.assert_called_once()

    def test_manager_bundle_refuses_missing_and_ambiguous_hip(self):
        from tools import neuralhub09_linux_prepare as linux
        libraries = self.home / "libraries"
        libraries.mkdir()
        with patch.object(linux, "prepare") as prepared:
            with self.assertRaisesRegex(ValueError, "found 0"):
                lab.prepare_manager_bundle(lab.lab_location(), self.proton,
                                           library_dirs=[libraries])
            for name in ("libamdhip64.so.7.0", "libamdhip64.so.7.1"):
                (libraries / name).write_bytes(b"test")
            with self.assertRaisesRegex(ValueError, "found 2"):
                lab.prepare_manager_bundle(lab.lab_location(), self.proton,
                                           library_dirs=[libraries])
            prepared.assert_not_called()

    def test_manager_auto_bundle_requires_consent(self):
        with patch.object(lab, "prepare_manager_bundle") as prepared:
            with self.assertRaisesRegex(ValueError, "approval"):
                lab.run_installed_manager(auto_wine_bundle=True)
            prepared.assert_not_called()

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
            lab._read_marker(root)

    def test_reused_lab_rejects_marker_redirection_and_tampered_setup(self):
        with patch.object(lab, "KNOWN_LOCAL_SIZE", self.installer.stat().st_size):
            root, metadata = lab.prepare(self.installer, self.proton)
            second_root, _ = lab.prepare(self.installer, self.proton)
            self.assertEqual(root, second_root)
            # Even with a valid marker hash, never execute a path provided by
            # the editable JSON marker outside the dedicated lab input dir.
            marker = root / lab.MARKER_NAME
            redirected = metadata.copy()
            redirected["staged_installer"] = str(self.proton)
            marker.write_text(json.dumps(redirected))
            with self.assertRaisesRegex(ValueError, "redirected"):
                lab.prepare(self.installer, self.proton)
            marker.write_text(json.dumps(metadata))
            staged = root / "input" / self.installer.name
            staged.write_bytes(b"MZ" + b"tampered" * 20)
            with self.assertRaisesRegex(ValueError, "modified"):
                lab.prepare(self.installer, self.proton)
            self.assertEqual(self.installer.read_bytes(), b"MZ" + b"x" * 100)

    def test_nonzero_vendor_setup_exit_is_not_marked_completed(self):
        root = lab.lab_location()
        responses = [
            {"status": "exited", "returncode": 0, "output_tail": "ok",
             "wine_unimplemented_function_errors": []},
            {"status": "exited", "returncode": 0,
             "output_tail": "Version REG_SZ win8",
             "wine_unimplemented_function_errors": []},
            {"status": "exited", "returncode": 47,
             "output_tail": "publisher setup failed",
             "wine_unimplemented_function_errors": []},
        ]
        metadata = {"proton": str(self.proton), "staged_installer": str(self.installer)}
        with (patch.object(lab, "prepare", return_value=(root, metadata)),
              patch.object(lab, "_run_logged", side_effect=responses) as called,
              patch.object(lab, "inventory", return_value={"status": "lab_inventory"})):
            result = lab.execute(self.installer, self.proton, 300)
        self.assertEqual(result["status"], "setup_exited_nonzero")
        self.assertEqual(result["installer_result"]["returncode"], 47)
        self.assertEqual(called.call_count, 3)

    def test_original_manager_requires_approval_before_any_vendor_launch(self):
        with patch.object(lab, "_run_logged") as execute:
            with self.assertRaisesRegex(ValueError, "approval"):
                lab.run_installed_manager()
            with self.assertRaisesRegex(ValueError, "approval"):
                lab.run_installed_manager(approved=True)
            execute.assert_not_called()

    def test_original_manager_executes_only_inside_marked_lab(self):
        root = lab.lab_location()
        drive = root / "compatdata/pfx/drive_c"
        manager = drive / "Program Files/NeuralHub/NeuralHub.exe"
        manager.parent.mkdir(parents=True)
        manager.write_bytes(b"MZ" + b"original-manager")
        marker = {"lab": lab.LAB_NAME,
                  "installer_sha256": lab.KNOWN_LOCAL_SHA256,
                  "proton": str(self.proton)}
        (root / lab.MARKER_NAME).write_text(json.dumps(marker))
        with (patch.object(lab, "_run_logged", return_value={
                "status": "exited", "returncode": 0, "log": "fixture",
                "wine_unimplemented_function_errors": []}) as executed,
              patch.object(lab, "inventory", return_value={"status": "lab_inventory"})):
            result = lab.run_installed_manager(
                approved=True, acknowledge_host_access=True)
        self.assertEqual(result["status"], "vendor_manager_exited")
        self.assertFalse(result["vendor_model_import_verified"])
        self.assertFalse(result["neuralhub_rendering_verified"])
        self.assertFalse(result["steam_prefix_modified_by_launcher"])
        self.assertEqual(executed.call_args.args[0],
                         [str(self.proton), "run", str(manager)])
        self.assertEqual(executed.call_args.args[1]["WINEPREFIX"],
                         str(root / "compatdata/pfx"))
        self.assertEqual(executed.call_args.args[1]["WINEDEBUG"], "-all,+err,+warn")

    def test_real_log_scan_finds_missing_dll_beyond_output_tail(self):
        import subprocess
        root = lab.lab_location()
        (root / "logs").mkdir(parents=True)
        def fake_run(command, **kwargs):
            kwargs["stdout"].write(
                "0024:err:module:import_dll Library MSVCP140.dll not found\\n")
            kwargs["stdout"].write("nothing happened\\n" * 1000)
            return subprocess.CompletedProcess(command, 53)
        with patch.object(lab.subprocess, "run", side_effect=fake_run):
            report = lab._run_logged(
                ["fake-proton", "run", "manager.exe"], {}, root,
                "neuralhub09-manager.log", 30)
        self.assertEqual(report["returncode"], 53)
        self.assertTrue(any("MSVCP140.dll" in line for line in
                            report["wine_loader_errors"]))
        self.assertNotIn("MSVCP140.dll", report["output_tail"])

    def test_manager_debug_endpoint_requires_explicit_port_and_is_local(self):
        root = lab.lab_location()
        manager = root / "compatdata/pfx/drive_c/users/steamuser/AppData/Local/Danielblnc/NeuralHub/NeuralHub.exe"
        manager.parent.mkdir(parents=True)
        manager.write_bytes(b"MZ" + b"manager")
        (root / lab.MARKER_NAME).write_text(json.dumps({
            "lab": lab.LAB_NAME, "installer_sha256": lab.KNOWN_LOCAL_SHA256,
            "proton": str(self.proton)}))
        def execute(cmd, env, root, name, timeout):
            flags = env["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"].split()
            self.assertIn("--remote-debugging-address=127.0.0.1", flags)
            self.assertIn("--remote-debugging-port=19327", flags)
            self.assertNotIn("--remote-allow-origins=*", flags)
            return {"status": "exited", "returncode": 0,
                    "wine_unimplemented_function_errors": []}
        with (patch.object(lab, "_run_logged", side_effect=execute),
              patch.object(lab, "inventory", return_value={})):
            result = lab.run_installed_manager(
                approved=True, acknowledge_host_access=True,
                webview_debug_port=19327)
        self.assertEqual(result["webview_debug_port"], 19327)
        self.assertTrue(result["webview_debugging_is_local_and_privileged"])
        with patch.object(lab, "_run_logged") as execute:
            with self.assertRaisesRegex(ValueError, "port must be"):
                lab.run_installed_manager(
                    approved=True, acknowledge_host_access=True,
                    webview_debug_port=80)
            execute.assert_not_called()

    def test_manager_software_webview_uses_child_only_flags(self):
        root = lab.lab_location()
        manager = root / "compatdata/pfx/drive_c/users/steamuser/AppData/Local/Danielblnc/NeuralHub/NeuralHub.exe"
        manager.parent.mkdir(parents=True)
        manager.write_bytes(b"MZ" + b"manager")
        (root / lab.MARKER_NAME).write_text(json.dumps({
            "lab": lab.LAB_NAME, "installer_sha256": lab.KNOWN_LOCAL_SHA256,
            "proton": str(self.proton)}))
        original = lab._environment(root)["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"]
        def run(cmd, env, root, name, timeout):
            flags = env["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"]
            self.assertTrue(flags.startswith(original))
            self.assertIn("--disable-gpu", flags.split())
            self.assertIn("--disable-gpu-compositing", flags.split())
            self.assertIn("--disable-gpu-rasterization", flags.split())
            self.assertIn("--disable-accelerated-2d-canvas", flags.split())
            self.assertEqual(env["WINEDEBUG"], "-all,+err,+warn")
            return {"status": "exited", "returncode": 0,
                    "wine_unimplemented_function_errors": []}
        with (patch.object(lab, "_run_logged", side_effect=run),
              patch.object(lab, "inventory", return_value={})):
            result = lab.run_installed_manager(
                approved=True, acknowledge_host_access=True,
                software_webview=True)
        self.assertTrue(result["software_webview"])
        self.assertFalse(result["gui_window_verified"])
        self.assertEqual(lab._environment(root)["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"],
                         original)

    def test_webview_win7_attempt_restores_original_isolated_win8(self):
        root = lab.lab_location()
        manager = root / "compatdata/pfx/drive_c/users/steamuser/AppData/Local/Danielblnc/NeuralHub/NeuralHub.exe"
        manager.parent.mkdir(parents=True)
        manager.write_bytes(b"MZ" + b"manager")
        (root / lab.MARKER_NAME).write_text(json.dumps({
            "lab": lab.LAB_NAME, "installer_sha256": lab.KNOWN_LOCAL_SHA256,
            "proton": str(self.proton)}))
        reg = root / "compatdata/pfx/user.reg"
        reg.write_text('[Software\\\\Wine\\\\AppDefaults\\\\msedgewebview2.exe] 123\n"Version"="win8"\n')
        calls = []
        def execute(cmd, env, root, name, timeout):
            calls.append((list(cmd), name))
            return {"status": "exited", "returncode": 0,
                    "wine_unimplemented_function_errors": []}
        with (patch.object(lab, "_run_logged", side_effect=execute),
              patch.object(lab, "inventory", return_value={})):
            result = lab.run_installed_manager(
                approved=True, acknowledge_host_access=True, webview_win7=True)
        self.assertTrue(result["webview_win7_attempted"])
        self.assertEqual(len(calls), 3)
        self.assertIn("win7", calls[0][0])
        self.assertIn("neuralhub09-manager.log", calls[1][1])
        self.assertIn("win8", calls[2][0])
        self.assertEqual(calls[0][0][2], "reg.exe")
        self.assertEqual(calls[2][0][2], "reg.exe")

    def test_webview_win7_refuses_unknown_baseline_without_writing(self):
        root = lab.lab_location()
        manager = root / "compatdata/pfx/drive_c/users/steamuser/AppData/Local/Danielblnc/NeuralHub/NeuralHub.exe"
        manager.parent.mkdir(parents=True)
        manager.write_bytes(b"MZ" + b"manager")
        (root / lab.MARKER_NAME).write_text(json.dumps({
            "lab": lab.LAB_NAME, "installer_sha256": lab.KNOWN_LOCAL_SHA256,
            "proton": str(self.proton)}))
        reg = root / "compatdata/pfx/user.reg"
        reg.write_text('[Software\\\\Wine\\\\AppDefaults\\\\msedgewebview2.exe] 123\n"Version"="win10"\n')
        with patch.object(lab, "_run_logged") as execute:
            with self.assertRaisesRegex(ValueError, "baseline not verified"):
                lab.run_installed_manager(
                    approved=True, acknowledge_host_access=True, webview_win7=True)
            execute.assert_not_called()

    def test_manager_x11_only_changes_isolated_child_environment(self):
        root = lab.lab_location()
        manager = root / "compatdata/pfx/drive_c/users/steamuser/AppData/Local/Danielblnc/NeuralHub/NeuralHub.exe"
        manager.parent.mkdir(parents=True)
        manager.write_bytes(b"MZ" + b"manager")
        (root / lab.MARKER_NAME).write_text(json.dumps({
            "lab": lab.LAB_NAME, "installer_sha256": lab.KNOWN_LOCAL_SHA256,
            "proton": str(self.proton)}))
        original_env = lab._environment
        def desktop_env(path):
            result = original_env(path)
            result.update({"DISPLAY": ":1", "WAYLAND_DISPLAY": "wayland-0",
                           "XDG_SESSION_TYPE": "wayland"})
            return result
        def run(cmd, env, root, name, timeout):
            self.assertEqual(env["DISPLAY"], ":1")
            self.assertNotIn("WAYLAND_DISPLAY", env)
            self.assertEqual(env["XDG_SESSION_TYPE"], "x11")
            self.assertTrue("neuralhub09-manager.log" in name)
            return {"status": "exited", "returncode": 0,
                    "wine_unimplemented_function_errors": []}
        with (patch.object(lab, "_environment", side_effect=desktop_env),
              patch.object(lab, "_run_logged", side_effect=run),
              patch.object(lab, "inventory", return_value={})):
            result = lab.run_installed_manager(
                approved=True, acknowledge_host_access=True, force_x11=True)
        self.assertTrue(result["forced_x11"])
        self.assertFalse(result["gui_window_verified"])

    def test_manager_x11_fails_safely_without_display(self):
        root = lab.lab_location()
        manager = root / "compatdata/pfx/drive_c/users/steamuser/AppData/Local/Danielblnc/NeuralHub/NeuralHub.exe"
        manager.parent.mkdir(parents=True)
        manager.write_bytes(b"MZ" + b"manager")
        (root / lab.MARKER_NAME).write_text(json.dumps({
            "lab": lab.LAB_NAME, "installer_sha256": lab.KNOWN_LOCAL_SHA256,
            "proton": str(self.proton)}))
        original_env = lab._environment
        def no_display(path):
            result = original_env(path)
            result.pop("DISPLAY", None)
            return result
        with (patch.object(lab, "_environment", side_effect=no_display),
              patch.object(lab, "_run_logged") as execute):
            with self.assertRaisesRegex(ValueError, "requires DISPLAY"):
                lab.run_installed_manager(
                    approved=True, acknowledge_host_access=True, force_x11=True)
            execute.assert_not_called()

    def test_manager_nonzero_exit_is_failure_not_success(self):
        root = lab.lab_location()
        manager = root / "compatdata/pfx/drive_c/users/steamuser/AppData/Local/Danielblnc/NeuralHub/NeuralHub.exe"
        manager.parent.mkdir(parents=True)
        manager.write_bytes(b"MZ" + b"manager")
        (root / lab.MARKER_NAME).write_text(json.dumps({
            "lab": lab.LAB_NAME, "installer_sha256": lab.KNOWN_LOCAL_SHA256,
            "proton": str(self.proton)}))
        with (patch.object(lab, "_run_logged", return_value={
                "status": "exited", "returncode": 1, "log": "fixture",
                "wine_unimplemented_function_errors": [
                    "cabinet.dll.CreateDecompressor"]}),
              patch.object(lab, "inventory", return_value={})):
            result = lab.run_installed_manager(
                approved=True, acknowledge_host_access=True)
        self.assertEqual(result["status"], "vendor_manager_failed")
        self.assertEqual(result["vendor_manager_exit_code"], 1)

    def test_original_manager_rejects_missing_marker_and_ambiguity(self):
        root = lab.lab_location()
        drive = root / "compatdata/pfx/drive_c"
        manager = drive / "Program Files/NeuralHub/NeuralHub.exe"
        manager.parent.mkdir(parents=True)
        manager.write_bytes(b"MZ" + b"first")
        with self.assertRaisesRegex(ValueError, "marker"):
            lab.installed_manager(root)
        (root / lab.MARKER_NAME).write_text(json.dumps({
            "lab": lab.LAB_NAME, "installer_sha256": lab.KNOWN_LOCAL_SHA256,
            "proton": str(self.proton)}))
        other = drive / "users/steamuser/AppData/Local/NeuralHub/NeuralHub.exe"
        other.parent.mkdir(parents=True)
        other.write_bytes(b"MZ" + b"second")
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            lab.installed_manager(root)
        other.unlink()
        manager.unlink()
        manager.symlink_to(self.proton)
        with self.assertRaisesRegex(ValueError, "unsafe"):
            lab.installed_manager(root)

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


    def test_webview_refresh_deletes_only_isolated_browser_profile(self):
        root = lab.lab_location()
        profile = (root / "compatdata/pfx/drive_c/users/steamuser/AppData/Local" /
                   "com.danielblnc.neuralhub/EBWebView")
        profile.mkdir(parents=True)
        (profile / "browser-state").write_bytes(b"old-browser-state")
        vendor_data = (root / "compatdata/pfx/drive_c/users/steamuser/AppData/Local" /
                       "Danielblnc/NeuralHub/data")
        vendor_data.mkdir(parents=True)
        (vendor_data / "index.ini").write_text("Models=HT, CC")
        (vendor_data / "nr-source.dll").write_bytes(b"model-unchanged")
        (root / lab.MARKER_NAME).write_text(json.dumps({"lab": lab.LAB_NAME}))
        self.assertTrue(lab.refresh_webview_profile(root))
        self.assertFalse(profile.exists())
        self.assertEqual(list(profile.parent.glob("EBWebView.backup-*")), [])
        self.assertEqual((vendor_data / "index.ini").read_text(),
                         "Models=HT, CC")
        self.assertEqual((vendor_data / "nr-source.dll").read_bytes(),
                         b"model-unchanged")
        self.assertFalse(lab.refresh_webview_profile(root))

    def test_webview_refresh_rejects_symlinked_profile(self):
        root = lab.lab_location()
        profile = (root / "compatdata/pfx/drive_c/users/steamuser/AppData/Local" /
                   "com.danielblnc.neuralhub/EBWebView")
        profile.parent.mkdir(parents=True)
        (root / lab.MARKER_NAME).write_text(json.dumps({"lab": lab.LAB_NAME}))
        profile.symlink_to(self.home, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "symlinked"):
            lab.refresh_webview_profile(root)
        self.assertTrue(profile.is_symlink())


    def test_manager_host_webview_software_switch_is_opt_in(self):
        root = lab.lab_location()
        manager = (root / "compatdata/pfx/drive_c/users/steamuser/AppData/Local" /
                   "Danielblnc/NeuralHub/NeuralHub.exe")
        manager.parent.mkdir(parents=True)
        manager.write_bytes(b"MZ" + b"manager")
        (root / lab.MARKER_NAME).write_text(json.dumps({
            "lab": lab.LAB_NAME, "installer_sha256": lab.KNOWN_LOCAL_SHA256,
            "proton": str(self.proton)}))
        calls = []
        def execute(cmd, env, root, name, timeout):
            calls.append((list(cmd), name))
            return {"status": "exited", "returncode": 0,
                    "wine_unimplemented_function_errors": []}
        with (patch.object(lab, "_run_logged", side_effect=execute),
              patch.object(lab, "inventory", return_value={})):
            baseline = lab.run_installed_manager(
                approved=True, acknowledge_host_access=True)
            test = lab.run_installed_manager(
                approved=True, acknowledge_host_access=True,
                host_webview_software_switch=True)
        self.assertNotIn("--edge-webview-switches=--disable-gpu", calls[0][0])
        self.assertEqual(calls[1][0][-1], "--edge-webview-switches=--disable-gpu")
        self.assertEqual(calls[1][0][2], str(manager))
        self.assertFalse(baseline["host_webview_software_switch"])
        self.assertTrue(test["host_webview_software_switch"])



if __name__ == "__main__":
    unittest.main()
