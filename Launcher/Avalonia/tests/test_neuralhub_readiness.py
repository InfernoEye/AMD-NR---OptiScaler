"""Read-only NeuralHub source/readiness receipts: never imply in-game support."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amdnr_launcher as launcher
import community_bridge as bridge
import neuralhub_readiness as readiness
import neuralhub_runtime_source as hub
import neuralhub_nr_input as nr


class NeuralHubReadinessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        from tools import neuralhub09_persistent_proton_lab as lab
        home = patch.object(lab.Path, "home", return_value=self.root)
        home.start()
        self.addCleanup(home.stop)
        self.cache = self.root / "private_cache"
        self.model = self.root / "owned_game" / nr.MODEL_NAME
        self.model.parent.mkdir()
        self.model.write_bytes(b"MZ" + b"original-model" * 60)
        self.model_inspection = patch.object(nr, "inspect_pe", return_value={
            "architecture": "x86_64", "file_version": "310.9.16.0"})
        self.model_inspection.start()
        self.addCleanup(self.model_inspection.stop)

    def test_empty_cache_is_read_only_and_refuses_install(self):
        with patch.object(bridge, "cache_dir", return_value=self.cache):
            report = readiness.inspect()
        self.assertFalse(report["installable"])
        self.assertTrue(report["read_only"])
        self.assertFalse(report["game_files_modified"])
        self.assertFalse(report["vendor_code_executed"])
        self.assertIn("gpu_rendering", report["missing"])
        self.assertFalse(self.cache.exists())

    def test_verified_owned_model_shows_only_source_readiness(self):
        nr.prepare(self.model, self.cache / "neuralhub-nr-input")
        report = readiness.inspect(self.cache)
        self.assertTrue(report["owned_nr_model_available"])
        self.assertEqual(report["owned_nr_model_file_version"], "310.9.16.0")
        self.assertTrue(report["cc_model_source_eligible"])
        self.assertFalse(report["neuralhub_09_rendering_verified"])
        self.assertFalse(report["installable"])
        self.assertIn("vendor_model_import", report["missing"])

    def test_real_host_code_object_inventory_is_separate_from_gpu_execution(self):
        host = self.root / "neuralhub_host.dll"
        host.write_bytes(b"MZ" + b"installed-host" * 22)
        with patch.object(hub, "inspect_pe", return_value={
                "architecture": "x86_64", "import_dlls": [],
                "exports": ["NeuralHub_HostStart"]}):
            hub.prepare(host, self.cache / "neuralhub-runtime-source")
        with patch.object(readiness.bundles, "inspect_host", return_value={
                "gfx1030_code_object_present": True,
                "gfx1030_code_object_count": 4}) as inspected:
            report = readiness.inspect(self.cache)
        self.assertEqual(inspected.call_count, 1)
        self.assertTrue(report["gfx1030_host_code_objects_present"])
        self.assertEqual(report["gfx1030_host_code_object_count"], 4)
        self.assertFalse(report["real_gpu_execution_verified"])
        self.assertFalse(report["installable"])
        self.assertIn("gpu_rendering", report["missing"])

    def test_invalid_fat_bundle_does_not_imply_gfx1030_compatibility(self):
        host = self.root / "neuralhub_host.dll"
        host.write_bytes(b"MZ" + b"installed-host" * 22)
        with patch.object(hub, "inspect_pe", return_value={
                "architecture": "x86_64", "import_dlls": [],
                "exports": ["NeuralHub_HostStart"]}):
            hub.prepare(host, self.cache / "neuralhub-runtime-source")
        with patch.object(readiness.bundles, "inspect_host",
                          side_effect=readiness.bundles.BundleFormatError("corrupt bundle")):
            report = readiness.inspect(self.cache)
        self.assertFalse(report["gfx1030_host_code_objects_present"])
        self.assertEqual(report["hip_fat_inventory_error"], "corrupt bundle")
        self.assertFalse(report["installable"])

    def test_dedicated_neuralhub_09_bridge_is_separate_from_legacy_hip_package(self):
        with patch.object(readiness.dedicated_hip7, "status", return_value={
                "ready": True, "location": str(self.cache / "neuralhub09-hip7-bridge-v1")
                }) as validated:
            report = readiness.inspect(self.cache)
        validated.assert_called_once_with(cache=self.cache)
        self.assertTrue(report["neuralhub_dedicated_hip7_bridge_verified"])
        self.assertFalse(report["experimental_hip7_package_verified"])
        self.assertNotIn("experimental_hip7_bridge", report["missing"])
        self.assertIn("vendor_model_import", report["missing"])
        self.assertIn("gpu_rendering", report["missing"])
        self.assertFalse(report["real_gpu_execution_verified"])
        self.assertFalse(report["neuralhub_09_rendering_verified"])
        self.assertFalse(report["installable"])

    def test_tampered_model_is_not_reported_ready(self):
        staged = nr.prepare(self.model, self.cache / "neuralhub-nr-input")
        (Path(staged["location"]) / nr.MODEL_NAME).write_bytes(b"tampered")
        report = readiness.inspect(self.cache)
        self.assertFalse(report["owned_nr_model_available"])
        self.assertIn("owned_nr_input", report["missing"])

    def test_verified_official_setup_source_and_host_are_separate(self):
        original = b"MZ" + b"official-neuralhub-09" * 32
        installer = self.root / hub.SETUP_FILENAME
        installer.write_bytes(original)
        digest = hashlib.sha256(original).hexdigest()
        with (patch.object(hub, "OFFICIAL_SETUP_SIZE", len(original)),
              patch.object(hub, "OFFICIAL_SETUP_SHA256", digest)):
            hub.prepare(installer, self.cache / "neuralhub-runtime-source")
            report = readiness.inspect(self.cache)
        self.assertTrue(report["official_setup_verified"])
        self.assertFalse(report["staged_host_available"])
        self.assertFalse(report["installable"])

    def test_locally_staged_host_does_not_count_as_verified_installer(self):
        host = self.root / "neuralhub_host.dll"
        host.write_bytes(b"MZ" + b"installed-host" * 22)
        with patch.object(hub, "inspect_pe", return_value={
                "architecture": "x86_64", "import_dlls": [],
                "exports": []}):
            hub.prepare(host, self.cache / "neuralhub-runtime-source")
        report = readiness.inspect(self.cache)
        self.assertFalse(report["official_setup_verified"])
        self.assertTrue(report["staged_host_available"])
        self.assertFalse(report["installable"])

    def test_host_receipt_with_parent_escape_is_rejected(self):
        folder = self.cache / "neuralhub-runtime-source" / "neuralhub-0.9.0-malicious"
        folder.mkdir(parents=True)
        (folder / hub.RECEIPT).write_text(json.dumps({
            "runtime": "0.9.0", "source_kind": "existing_host_directory",
            "host_sha256": "a" * 64, "host_size": 1024,
            "staged_filename": "neuralhub_host.dll",
            "companions": [{"name": "ffx/../../outside.dll",
                            "sha256": "b" * 64, "size": 42}],
            "runtime_version_verified": False, "source_verification": "local_SHA256_only",
            "installable": False,
        }))
        with patch.object(hub, "_verify_prepared_cache") as verify:
            report = readiness.inspect(self.cache)
            verify.assert_not_called()
        self.assertFalse(report["staged_host_available"])

    def test_no_proton_or_vendor_code_runs_during_readiness(self):
        with (patch.object(bridge, "cache_dir", return_value=self.cache),
              patch.object(hub, "execute_official_setup_in_lab") as vendor_exec,
              patch.object(hub, "fetch_official_setup") as download,
              patch.object(nr, "prepare_best_installed") as scan_and_copy):
            readiness.inspect()
        vendor_exec.assert_not_called()
        download.assert_not_called()
        scan_and_copy.assert_not_called()

    def test_real_launcher_readiness_cli_returns_safe_json(self):
        with (patch.object(bridge, "cache_dir", return_value=self.cache),
              patch.object(sys, "argv",
                           ["amdnr_launcher", "--neuralhub-readiness-json"])):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(launcher.main(), 0)
        data = json.loads(output.getvalue())
        self.assertEqual(data["runtime"], "0.9.0")
        self.assertTrue(data["read_only"])
        self.assertFalse(data["installable"])


    def test_vendor_model_import_verified_without_downloading_or_running_vendor(self):
        from tools import neuralhub09_persistent_proton_lab as lab
        root = self.root / "isolated_lab"
        data = (root / "compatdata/pfx/drive_c/users/steamuser/AppData/Local" /
                "Danielblnc/NeuralHub/data")
        data.mkdir(parents=True)
        (root / lab.MARKER_NAME).write_text(json.dumps({
            "lab": lab.LAB_NAME,
            "installer_sha256": hub.OFFICIAL_SETUP_SHA256}))
        content = b"MZ" + b"owned-vendor-import" * 100
        sha = hashlib.sha256(content).hexdigest()
        filename = f"nr-{sha}.dll"
        (data / filename).write_bytes(content)
        (data / "index.ini").write_text(
            "[nr]\nFile=" + filename + "\nSha256=" + sha +
            "\nFileVersion=310.9.16.0\nModels=HT, CC\n")
        with (patch.object(lab, "lab_location", return_value=root),
              patch.object(lab, "_safe_lab"),
              patch.object(hub, "fetch_official_setup") as download):
            report = readiness.inspect(self.cache)
            download.assert_not_called()
        self.assertTrue(report["vendor_model_import_verified"])
        self.assertEqual(report["vendor_model_import_models"], ["HT", "CC"])
        self.assertEqual(report["vendor_model_import_file_version"],
                         "310.9.16.0")
        self.assertNotIn("vendor_model_import", report["missing"])
        self.assertFalse(report["installable"])
        self.assertFalse(report["real_gpu_execution_verified"])
        # Tampering with the proprietary import never enables installation.
        (data / filename).write_bytes(b"tampered")
        with (patch.object(lab, "lab_location", return_value=root),
              patch.object(lab, "_safe_lab")):
            tampered = readiness.inspect(self.cache)
        self.assertFalse(tampered["vendor_model_import_verified"])

    def test_vendor_index_path_escape_and_symlinks_are_rejected(self):
        from tools import neuralhub09_persistent_proton_lab as lab
        root = self.root / "isolated_lab"
        data = (root / "compatdata/pfx/drive_c/users/steamuser/AppData/Local" /
                "Danielblnc/NeuralHub/data")
        data.mkdir(parents=True)
        (root / lab.MARKER_NAME).write_text(json.dumps({
            "lab": lab.LAB_NAME,
            "installer_sha256": hub.OFFICIAL_SETUP_SHA256}))
        (data / "index.ini").write_text(
            "[nr]\nFile=../../other.dll\nSha256=" + "a" * 64 +
            "\nFileVersion=310.9.16.0\nModels=HT, CC\n")
        with (patch.object(lab, "lab_location", return_value=root),
              patch.object(lab, "_safe_lab")):
            self.assertFalse(readiness.inspect_vendor_model_import()["verified"])
        (data / "index.ini").unlink()
        (data / "index.ini").symlink_to(self.model)
        with (patch.object(lab, "lab_location", return_value=root),
              patch.object(lab, "_safe_lab")):
            self.assertFalse(readiness.inspect_vendor_model_import()["verified"])



if __name__ == "__main__":
    unittest.main()
