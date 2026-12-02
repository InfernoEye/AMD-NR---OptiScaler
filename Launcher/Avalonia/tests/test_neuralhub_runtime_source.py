"""Offline tests: user-owned NeuralHub host source staging is transactional."""
import json
import contextlib
import io
import hashlib
import subprocess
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
        (self.ffx / "LICENSE_AMD_FSR_SDK.txt").write_text("Publisher AMD FSR license\n")
        patcher = patch.object(nh, "inspect_pe", return_value={
            "architecture": "x86_64", "import_dlls": ["amdhip64_7.dll", "amdxc64.dll"],
            "exports": ["NeuralHubCreate"]})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_launcher_runs_only_consent_gated_neuralhub_09_manager(self):
        from tools import neuralhub09_persistent_proton_lab as lab
        with patch.object(lab, "run_installed_manager",
                          return_value={"status": "vendor_manager_exited",
                                        "vendor_model_import_verified": False}) as run:
            for argv, allowed in (
                (["amdnr_launcher", "--neuralhub-lab-manager"], False),
                (["amdnr_launcher", "--neuralhub-lab-manager",
                  "--neuralhub-approve-vendor-execution",
                  "--neuralhub-acknowledge-host-access"], True),
            ):
                with self.subTest(approved=allowed), patch.object(sys, "argv", argv):
                    stream = io.StringIO()
                    with contextlib.redirect_stdout(stream):
                        # Prevent a mock from accidentally bypassing consent;
                        # the real lab checks both approval flags.
                        result = launcher.main()
                    self.assertEqual(result, 0)
                    self.assertEqual(run.call_args.kwargs["approved"], allowed)
                    self.assertEqual(
                        run.call_args.kwargs["acknowledge_host_access"], allowed)
                    self.assertEqual(json.loads(stream.getvalue())["vendor_model_import_verified"],
                                     False)
            self.assertEqual(run.call_count, 2)

    def test_launcher_propagates_native_cabinet_and_manager_failure(self):
        from tools import neuralhub09_persistent_proton_lab as lab
        cabinet = self.root / "cabinet.dll"
        cabinet.write_bytes(b"fixture")
        with patch.object(lab, "run_installed_manager", return_value={
                "status": "vendor_manager_failed",
                "vendor_manager_exit_code": 1}) as run:
            with patch.object(sys, "argv", [
                    "amdnr_launcher", "--neuralhub-lab-manager",
                    "--neuralhub-native-cabinet", str(cabinet),
                    "--neuralhub-approve-vendor-execution",
                    "--neuralhub-acknowledge-host-access"]):
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(launcher.main(), 1)
            self.assertEqual(run.call_args.kwargs["native_cabinet"], cabinet)
            self.assertTrue(run.call_args.kwargs["approved"])

    def test_original_setup_stages_intact_through_launcher(self):
        setup = self.source / "NeuralHub_v0.9.0_setup.exe"
        original = b"MZ" + b"official-setup-fixture" * 24
        setup.write_bytes(original)
        pinned_size = patch.object(nh, "OFFICIAL_SETUP_SIZE", len(original))
        pinned_sha = patch.object(nh, "OFFICIAL_SETUP_SHA256",
                                  hashlib.sha256(original).hexdigest())
        pinned_size.start()
        pinned_sha.start()
        self.addCleanup(pinned_size.stop)
        self.addCleanup(pinned_sha.stop)
        with patch.object(nh, "inspect_pe") as inspect:
            info = nh.inventory(setup)
            self.assertEqual(info["source_kind"], "original_setup_executable")
            self.assertEqual(info["staged_filename"], "NeuralHub_v0.9.0_setup.exe")
            self.assertFalse(info["installable"])
            self.assertTrue(info["runtime_version_verified"])
            self.assertTrue(info["release_asset_sha256_verified"])
            self.assertFalse(info["vendor_code_executed"])
            inspect.assert_not_called()
        cache = self.root / "private_cache"
        with (patch.object(bridge, "cache_dir", return_value=cache),
              patch.object(sys, "argv",
                           ["amdnr_launcher", "--neuralhub-host-prepare", str(setup)])):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(launcher.main(), 0)
        result = json.loads(output.getvalue())
        self.assertEqual(result["source_kind"], "original_setup_executable")
        self.assertTrue(result["prepared"])
        self.assertFalse(result["installable"])
        staged = Path(result["location"])
        self.assertEqual((staged / setup.name).read_bytes(), original)
        self.assertEqual(setup.read_bytes(), original)
        receipt = json.loads((staged / nh.RECEIPT).read_text())
        self.assertEqual(receipt["source_kind"], "original_setup_executable")
        self.assertTrue(receipt["release_asset_sha256_verified"])
        self.assertEqual(receipt["host_sha256"], nh._digest(setup))
        self.assertEqual(sorted(x.name for x in staged.iterdir()), [nh.RECEIPT, setup.name])
        again = nh.prepare(setup, cache / "neuralhub-runtime-source")
        self.assertTrue(again["reused"])
        (staged / setup.name).write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError, "modified or incomplete"):
            nh.prepare(setup, cache / "neuralhub-runtime-source")

    def test_local_setup_rejects_wrong_publisher_checksum(self):
        setup = self.source / nh.SETUP_FILENAME
        bytes_on_disk = b"MZ" + b"spoofed-installer" * 24
        setup.write_bytes(bytes_on_disk)
        with (patch.object(nh, "OFFICIAL_SETUP_SIZE", len(bytes_on_disk)),
              patch.object(nh, "OFFICIAL_SETUP_SHA256", "0" * 64)):
            with self.assertRaisesRegex(ValueError, "official v0.9.0 release"):
                nh.inventory(setup)
            with self.assertRaisesRegex(ValueError, "official v0.9.0 release"):
                nh.prepare(setup, self.root / "private_cache")
        self.assertFalse((self.root / "private_cache").exists())

    def test_original_setup_rejects_non_pe_or_symlink(self):
        setup = self.source / "NeuralHub_v0.9.0_setup.exe"
        setup.write_bytes(b"no" + b"x" * 120)
        with self.assertRaisesRegex(ValueError, "Windows PE"):
            nh.inventory(setup)
        setup.unlink()
        setup.symlink_to(self.host)
        with self.assertRaisesRegex(ValueError, "regular"):
            nh.inventory(setup)

    def test_invalid_installer_version_is_not_mislabeled_as_09(self):
        setup = self.source / "NeuralHub_v0.8.0_setup.exe"
        setup.write_bytes(b"MZ" + b"foo" * 40)
        with self.assertRaisesRegex(ValueError, "neuralhub_host.dll"):
            nh.inventory(setup)

    def test_official_setup_auto_download_and_reuse(self):
        payload = b"MZ" + b"official-neuralhub-09-fixture" * 24
        digest = hashlib.sha256(payload).hexdigest()
        cache = self.root / "automatic"
        calls = []
        def opener(url, timeout):
            self.assertEqual(url, nh.OFFICIAL_SETUP_URL)
            self.assertGreater(timeout, 0)
            calls.append(url)
            return io.BytesIO(payload)
        with (patch.object(nh, "OFFICIAL_SETUP_SHA256", digest),
              patch.object(nh, "OFFICIAL_SETUP_SIZE", len(payload))):
            report = nh.prepare_official_setup(cache, opener=opener)
            self.assertTrue(report["prepared"])
            self.assertTrue(report["release_asset_sha256_verified"])
            self.assertEqual(report["source_kind"], "original_setup_executable")
            self.assertFalse(report["installable"])
            staged = Path(report["location"]) / nh.SETUP_FILENAME
            self.assertEqual(staged.read_bytes(), payload)
            again = nh.prepare_official_setup(
                cache, opener=lambda *args, **kwargs: self.fail("cache should be reused"))
            self.assertTrue(again["reused"])
            self.assertEqual(len(calls), 1)
            (cache / "official-download" / nh.SETUP_FILENAME).write_bytes(b"tampered")
            with self.assertRaisesRegex(ValueError, "modified"):
                nh.prepare_official_setup(cache, opener=opener)

    def test_official_setup_mismatch_cannot_create_verified_cache(self):
        payload = b"MZ" + b"other-content" * 15
        cache = self.root / "automatic"
        with (patch.object(nh, "OFFICIAL_SETUP_SIZE", len(payload)),
              patch.object(nh, "OFFICIAL_SETUP_SHA256", "0" * 64)):
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                nh.prepare_official_setup(cache, opener=lambda *args, **kwargs: io.BytesIO(payload))
        self.assertEqual(list((cache / "official-download").iterdir()), [])
        self.assertFalse((cache / "neuralhub-runtime-source").exists())

    def test_official_setup_truncated_or_oversized_is_refused(self):
        payload = b"MZ" + b"noise" * 15
        for expected_size in (len(payload) - 1, len(payload) + 1):
            with self.subTest(expected_size=expected_size):
                cache = self.root / ("cache-" + str(expected_size))
                with (patch.object(nh, "OFFICIAL_SETUP_SIZE", expected_size),
                      patch.object(nh, "OFFICIAL_SETUP_SHA256", hashlib.sha256(payload).hexdigest())):
                    with self.assertRaises(ValueError):
                        nh.prepare_official_setup(cache, opener=lambda *args, **kwargs: io.BytesIO(payload))
                self.assertEqual(list((cache / "official-download").iterdir()), [])

    def test_launcher_official_prepare_requires_no_manual_file_picker(self):
        payload = b"MZ" + b"official-09" * 25
        with (patch.object(nh, "OFFICIAL_SETUP_SHA256", hashlib.sha256(payload).hexdigest()),
              patch.object(nh, "OFFICIAL_SETUP_SIZE", len(payload)),
              patch.object(nh.urllib.request, "urlopen", side_effect=lambda *args, **kwargs: io.BytesIO(payload)),
              patch.object(bridge, "cache_dir", return_value=self.root / "launcher-cache"),
              patch.object(sys, "argv", ["amdnr_launcher", "--neuralhub-official-prepare"])):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(launcher.main(), 0)
        report = json.loads(output.getvalue())
        self.assertTrue(report["prepared"])
        self.assertEqual(report["source_kind"], "original_setup_executable")
        self.assertTrue(report["release_asset_sha256_verified"])
        self.assertFalse(report["game_files_modified"])
        self.assertFalse(report["installable"])

    def test_import_host_from_isolated_proton_lab_without_game_mutation(self):
        from tools import neuralhub09_persistent_proton_lab as lab
        root = self.root / ".cache/amdnr-linux" / lab.LAB_NAME
        root.mkdir(parents=True)
        (root / lab.MARKER_NAME).write_text(json.dumps({
            "lab": lab.LAB_NAME, "installer_sha256": nh.OFFICIAL_SETUP_SHA256
        }))
        host_dir = root / "compatdata/pfx/drive_c/users/user/AppData/Local/Danielblnc/NeuralHub"
        host_dir.mkdir(parents=True)
        (host_dir / "neuralhub_host.dll").write_bytes(self.host.read_bytes())
        with patch.object(lab.Path, "home", return_value=self.root):
            found = nh.find_host_in_proton_lab()
            self.assertEqual(found, host_dir / "neuralhub_host.dll")
            result = nh.prepare_host_from_proton_lab(self.root / "private_cache")
        self.assertTrue(result["prepared"])
        self.assertFalse(result["installable"])
        self.assertEqual(result["source_origin"], "isolated_vendor_proton_lab")
        self.assertEqual((Path(result["location"]) / "neuralhub_host.dll").read_bytes(),
                         self.host.read_bytes())

    def test_isolated_lab_import_rejects_wrong_publisher_setup(self):
        from tools import neuralhub09_persistent_proton_lab as lab
        root = self.root / ".cache/amdnr-linux" / lab.LAB_NAME
        root.mkdir(parents=True)
        (root / lab.MARKER_NAME).write_text(json.dumps({
            "lab": lab.LAB_NAME, "installer_sha256": "0" * 64
        }))
        with patch.object(lab.Path, "home", return_value=self.root):
            with self.assertRaisesRegex(ValueError, "official pinned"):
                nh.find_host_in_proton_lab()

    def test_isolated_lab_import_refuses_ambiguous_hosts(self):
        from tools import neuralhub09_persistent_proton_lab as lab
        root = self.root / ".cache/amdnr-linux" / lab.LAB_NAME
        root.mkdir(parents=True)
        (root / lab.MARKER_NAME).write_text(json.dumps({
            "lab": lab.LAB_NAME, "installer_sha256": nh.OFFICIAL_SETUP_SHA256
        }))
        drive = root / "compatdata/pfx/drive_c"
        for user in ("user1", "user2"):
            folder = drive / "users" / user / "AppData/Local/Danielblnc/NeuralHub"
            folder.mkdir(parents=True)
            (folder / "neuralhub_host.dll").write_bytes(self.host.read_bytes())
        with patch.object(lab.Path, "home", return_value=self.root):
            with self.assertRaisesRegex(ValueError, "Multiple NeuralHub hosts"):
                nh.find_host_in_proton_lab()

    def test_launcher_imports_existing_lab_host_without_game_paths(self):
        cache = self.root / "private_cache"
        canned = {"prepared": True, "installable": False,
                  "source_origin": "isolated_vendor_proton_lab"}
        with (patch.object(bridge, "cache_dir", return_value=cache),
              patch.object(nh, "prepare_host_from_proton_lab", return_value=canned) as importing,
              patch.object(sys, "argv", ["amdnr_launcher", "--neuralhub-lab-import"])):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(launcher.main(), 0)
        importing.assert_called_once_with(cache)
        self.assertEqual(json.loads(output.getvalue())["source_origin"],
                         "isolated_vendor_proton_lab")

    def test_vendor_lab_requires_approval_before_download_or_execution(self):
        from tools import neuralhub09_persistent_proton_lab as lab
        with (patch.object(nh, "fetch_official_setup") as download,
              patch.object(lab, "execute") as execute):
            for approved, host_access in ((False, False), (True, False), (False, True)):
                with self.subTest(approved=approved, host_access=host_access):
                    with self.assertRaisesRegex(ValueError, "approval"):
                        nh.execute_official_setup_in_lab(
                            self.root / "private_cache", self.root / "proton",
                            approved=approved, acknowledge_host_access=host_access)
            download.assert_not_called()
            execute.assert_not_called()

    def test_vendor_lab_executes_only_pinned_source_and_imports_host(self):
        from tools import neuralhub09_persistent_proton_lab as lab
        proton = self.root / "proton"
        proton.write_text("test runner")
        approved_report = {"status": "setup_test_completed", "inventory": {},
                           "installer_result": {"returncode": 0}}
        staged = {"prepared": True, "receipt": str(self.root / "staged.json")}
        with (patch.object(nh, "fetch_official_setup", return_value=self.host) as download,
              patch.object(lab, "execute", return_value=approved_report) as execute,
              patch.object(nh, "prepare_host_from_proton_lab", return_value=staged) as importer):
            result = nh.execute_official_setup_in_lab(
                self.root / "private_cache", proton,
                approved=True, acknowledge_host_access=True)
        self.assertEqual(download.call_count, 1)
        execute.assert_called_once_with(self.host, proton, 300)
        importer.assert_called_once_with(self.root / "private_cache")
        self.assertTrue(result["host_staged"])
        self.assertFalse(result["installable"])
        self.assertTrue(result["vendor_code_executed"])
        self.assertFalse(result["game_files_modified_by_launcher"])

    def test_vendor_lab_registry_failure_does_not_claim_vendor_executed(self):
        from tools import neuralhub09_persistent_proton_lab as lab
        with (patch.object(nh, "fetch_official_setup", return_value=self.host),
              patch.object(lab, "execute",
                           return_value={"status": "webview_override_failed"}),
              patch.object(nh, "prepare_host_from_proton_lab") as importing):
            report = nh.execute_official_setup_in_lab(
                self.root / "private_cache", self.root / "proton",
                approved=True, acknowledge_host_access=True)
        self.assertFalse(report["vendor_code_executed"])
        self.assertFalse(report["host_staged"])
        importing.assert_not_called()

    def test_vendor_lab_failed_setup_never_claims_host_or_install(self):
        from tools import neuralhub09_persistent_proton_lab as lab
        with (patch.object(nh, "fetch_official_setup", return_value=self.host),
              patch.object(lab, "execute",
                           return_value={"status": "setup_test_timeout"}) as execute,
              patch.object(nh, "prepare_host_from_proton_lab") as importer):
            result = nh.execute_official_setup_in_lab(
                self.root / "private_cache", self.root / "proton",
                approved=True, acknowledge_host_access=True)
        self.assertEqual(result["status"], "setup_test_timeout")
        self.assertFalse(result["host_staged"])
        importer.assert_not_called()

    def test_launcher_vendor_lab_action_requires_explicit_approval_flags(self):
        with patch.object(sys, "argv",
                          ["amdnr_launcher", "--neuralhub-lab-setup-proton", str(self.root / "proton")]):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(launcher.main(), 1)
        self.assertIn("approval", json.loads(output.getvalue())["error"])

    def test_isolated_lab_hip_setting_config_and_rollback(self):
        from tools import neuralhub09_persistent_proton_lab as lab
        root = self.root / ".cache/amdnr-linux" / lab.LAB_NAME
        root.mkdir(parents=True)
        (root / lab.MARKER_NAME).write_text(json.dumps({
            "lab": lab.LAB_NAME, "installer_sha256": nh.OFFICIAL_SETUP_SHA256
        }))
        vendor = root / "compatdata/pfx/drive_c/users/user/AppData/Local/Danielblnc/NeuralHub"
        vendor.mkdir(parents=True)
        (root / "logs").mkdir()
        settings = vendor / "settings.ini"
        previous = b"[Compute]\\nBackend=Auto\\n[Other]\\nPreserve=1\\n"
        settings.write_bytes(previous)
        with patch.object(lab.Path, "home", return_value=self.root):
            with self.assertRaisesRegex(ValueError, "approval"):
                nh.configure_isolated_lab_hip()
            self.assertEqual(settings.read_bytes(), previous)
            result = nh.configure_isolated_lab_hip(approved=True)
            self.assertTrue(result["changed"])
            self.assertFalse(result["installable"])
            self.assertFalse(result["game_files_modified"])
            self.assertIn(b"Backend=HIP", settings.read_bytes())
            repeat = nh.configure_isolated_lab_hip(approved=True)
            self.assertFalse(repeat["changed"])
            self.assertTrue(repeat["already_configured"])
            self.assertTrue(repeat["recovery_required"])
            back = nh.restore_isolated_lab_hip()
        self.assertTrue(back["restored"])
        self.assertEqual(settings.read_bytes(), previous)

    def test_isolated_lab_hip_refuses_unmarked_or_wrong_setup(self):
        from tools import neuralhub09_persistent_proton_lab as lab
        root = self.root / ".cache/amdnr-linux" / lab.LAB_NAME
        root.mkdir(parents=True)
        (root / lab.MARKER_NAME).write_text(json.dumps({
            "lab": lab.LAB_NAME, "installer_sha256": "0" * 64
        }))
        with patch.object(lab.Path, "home", return_value=self.root):
            with self.assertRaisesRegex(ValueError, "official pinned"):
                nh.configure_isolated_lab_hip(approved=True)
            with self.assertRaisesRegex(ValueError, "official pinned"):
                nh.restore_isolated_lab_hip()

    def test_launcher_isolated_lab_hip_config_requires_approval_flag(self):
        with patch.object(sys, "argv",
                          ["amdnr_launcher", "--neuralhub-lab-hip-config"]):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(launcher.main(), 1)
        self.assertIn("approval", json.loads(output.getvalue())["error"])

    def test_gpu_interop_requires_approval_and_compiled_bridge(self):
        from tools import proton_d3d12_hip_probe as probe
        with (patch.object(bridge, "experimental_hip7_receipt", return_value=None),
              patch.object(probe, "probe") as gpu):
            with self.assertRaisesRegex(ValueError, "approval"):
                nh.verify_experimental_gpu_interop(self.root / "proton")
            with self.assertRaisesRegex(ValueError, "Prepare the checksum-verified"):
                nh.verify_experimental_gpu_interop(self.root / "proton", approved=True)
            gpu.assert_not_called()

    def test_gpu_interop_invokes_bidirectional_verified_private_bridge(self):
        from tools import proton_d3d12_hip_probe as probe
        from tools import neuralhub09_hip_kernel_smoke as kernel
        package = self.root / "experimental-bridge"
        with (patch.object(bridge, "prepared_path", return_value=package) as locate,
              patch.object(bridge, "experimental_hip7_receipt",
                           return_value={"schema": 1}),
              patch.object(probe, "probe",
                           return_value={"passed": True, "game_files_modified": False}) as gpu,
              patch.object(kernel, "probe",
                           return_value={"passed": True, "hip_kernel_execution_verified": True}) as kernels):
            result = nh.verify_experimental_gpu_interop(
                self.root / "proton", approved=True)
        locate.assert_called_once_with(
            "lmxxf", bridge.DEFAULT_HOST_VERSION, experimental_hip7=True)
        gpu.assert_called_once_with(
            self.root / "proton", package=package, import_hip=True,
            d3d12_readback=True, bidirectional=True,
            texture_from_import=True, compiler="winegcc")
        kernels.assert_called_once_with(
            self.root / "proton", package, gpu_arch="auto", winegcc="winegcc")
        self.assertTrue(result["gpu_interop_passed"])
        self.assertTrue(result["hip_kernel_execution_verified"])
        self.assertFalse(result["neuralhub_09_rendering_verified"])
        self.assertTrue(result["imported_buffer_texture_object_requested"])
        self.assertFalse(result["texture_sampling_verified"])
        self.assertFalse(result["installable"])
        self.assertFalse(result["game_files_modified"])

    def test_launcher_accepts_explicit_non_rdna2_rocm_gpu_target(self):
        from tools import proton_d3d12_hip_probe as probe
        from tools import neuralhub09_hip_kernel_smoke as kernel
        package = self.root / "experimental-bridge"
        with (patch.object(bridge, "prepared_path", return_value=package),
              patch.object(bridge, "experimental_hip7_receipt",
                           return_value={"schema": 1}),
              patch.object(probe, "probe", return_value={"passed": True}),
              patch.object(kernel, "probe",
                           return_value={"passed": True, "gpu_arch": "gfx1100"}) as launch):
            report = nh.verify_experimental_gpu_interop(
                self.root / "proton", approved=True, gpu_arch="gfx1100")
        launch.assert_called_once_with(
            self.root / "proton", package, gpu_arch="gfx1100", winegcc="winegcc")
        self.assertEqual(report["gpu_arch"], "gfx1100")
        self.assertTrue(report["hip_kernel_execution_verified"])
        self.assertFalse(report["installable"])

    def test_gfx1030_kernel_failure_never_marks_neuralhub_installable(self):
        from tools import proton_d3d12_hip_probe as probe
        from tools import neuralhub09_hip_kernel_smoke as kernel
        with (patch.object(bridge, "experimental_hip7_receipt",
                           return_value={"schema": 1}),
              patch.object(probe, "probe", return_value={"passed": True}),
              patch.object(kernel, "probe", return_value={"passed": False})):
            result = nh.verify_experimental_gpu_interop(
                self.root / "proton", approved=True)
        self.assertEqual(result["status"], "hip_kernel_failed")
        self.assertTrue(result["gpu_interop_passed"])
        self.assertFalse(result["hip_kernel_execution_verified"])
        self.assertFalse(result["installable"])
        self.assertFalse(result["neuralhub_09_rendering_verified"])

    def test_gpu_interop_failure_does_not_authorize_neuralhub_install(self):
        from tools import proton_d3d12_hip_probe as probe
        with (patch.object(bridge, "experimental_hip7_receipt",
                           return_value={"schema": 1}),
              patch.object(probe, "probe", return_value={"passed": False})):
            result = nh.verify_experimental_gpu_interop(
                self.root / "proton", approved=True)
        self.assertEqual(result["status"], "d3d12_hip_interop_failed")
        self.assertFalse(result["gpu_interop_passed"])
        self.assertFalse(result["installable"])

    def test_launcher_gpu_interop_requires_approval(self):
        with patch.object(sys, "argv",
                          ["amdnr_launcher", "--neuralhub-gpu-interop-proton", str(self.root / "proton")]):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(launcher.main(), 1)
        self.assertIn("approval", json.loads(output.getvalue())["error"])

    def test_launcher_gpu_timeout_returns_json_not_unhandled_traceback(self):
        with (patch.object(nh, "verify_experimental_gpu_interop",
                           side_effect=subprocess.TimeoutExpired("proton", 120)),
              patch.object(sys, "argv",
                           ["amdnr_launcher", "--neuralhub-gpu-interop-proton",
                            str(self.root / "proton"), "--neuralhub-approve-gpu-interop"])):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(launcher.main(), 1)
        result = json.loads(output.getvalue())
        self.assertEqual(result["status"], "neuralhub_source_error")
        self.assertIn("timed out", result["error"])

    def test_inventory_is_read_only(self):
        result = nh.inventory(self.host)
        self.assertEqual(result["runtime"], "0.9.0")
        self.assertEqual(result["host_architecture"], "x86_64")
        self.assertEqual(result["host_imports"], ["amdhip64_7.dll", "amdxc64.dll"])
        self.assertEqual(len(result["companions"]), 2)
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
        self.assertEqual((staged / "ffx/LICENSE_AMD_FSR_SDK.txt").read_bytes(),
                         (self.ffx / "LICENSE_AMD_FSR_SDK.txt").read_bytes())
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
