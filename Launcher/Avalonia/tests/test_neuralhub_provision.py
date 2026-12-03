from pathlib import Path
import hashlib
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import neuralhub_provision as provision


class OfficialProvisionTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.cache = self.root / "cache"
        self.live = self.root / "game"
        self.live.mkdir()
        self.exe = self.live / "Shipping.exe"
        self.exe.write_bytes(b"game executable")
        (self.live / "version.dll").write_bytes(b"existing AMDNR")
        self.ctx = SimpleNamespace(executable=self.exe, appid="123", proton=self.root/"proton",
                                   guard=lambda: None)
        self.host, self.runtime = "0.3.5.8.30", "0.9.0"
        self.workspace = provision.workspace_for(self.cache, self.ctx, self.host, self.runtime)
        self.workspace.mkdir(parents=True)
        self.target = provision._target(self.workspace, self.ctx)
        self.target.parent.mkdir()
        self.target.write_bytes(self.exe.read_bytes())
        self.vendor = self.workspace / provision.prep.lab.LAB_NAME / provision.prep.VENDOR_RELATIVE
        self.vendor.mkdir(parents=True)
        discovery = patch.object(provision.prep.nr, "find_in_installed_steam_games", return_value=[])
        discovery.start()
        self.addCleanup(discovery.stop)
        native = patch.object(provision.prep.linux, "probe_native_hip", return_value={
            "runtime_version_raw": 71600000, "driver_version_raw": 71600000,
            "device_count": 1, "devices": [{"name": "fixture GPU", "pci": "0000:01:00.0"}]})
        native.start()
        self.addCleanup(native.stop)
        source = patch.object(provision.prep.linux, "verify_native_source", return_value=self.root/"libamdhip64.so.7")
        source.start()
        self.addCleanup(source.stop)
        discovery_hip = patch.object(provision.prep.linux, "discover_native_hip", return_value=self.root/"libamdhip64.so.7")
        discovery_hip.start()
        self.addCleanup(discovery_hip.stop)

    def test_provision_download_contract_and_resume(self):
        # Exercise the actual acquisition API, not a permissive mock of its
        # four-field asset specification.
        acquire = provision.prep.acquire
        name = "NeuralHub_v0.9.0_setup.exe"
        asset_cache = self.cache / "neuralhub-assets"
        def cached(name, data):
            digest = hashlib.sha256(data).hexdigest()
            folder = asset_cache / digest
            folder.mkdir(parents=True, exist_ok=True)
            (folder / name).write_bytes(data)
            return ("https://github.com/example/releases/download/v1/" + name,
                    digest, len(data), len(data))
        spec = cached(name, b"MZ official installer fixture")
        archive_name = provision.prep.community.ARCHIVE
        archive_spec = cached(archive_name, b"compatibility fixture")
        native = self.root / "libamdhip64.so.7"
        bundle = self.workspace / provision.prep.LINUX_BUNDLE
        def build(*args, **kwargs):
            bundle.mkdir()
        with patch.object(acquire, "setup_asset", return_value=(name, spec)) as metadata, patch.dict(acquire.SPECS, {archive_name: archive_spec}), patch.object(provision.prep.linux, "discover_native_hip", return_value=native), patch.object(provision.prep.linux, "prepare", side_effect=build) as compile_bundle, patch.object(provision.prep.launch, "verify"), patch.object(provision.prep.lab, "installed_manager", return_value=self.vendor/"manager.exe"):
            first = provision.provision(self.cache, self.ctx, self.host, self.runtime, approved=True)
            self.assertEqual(first["phase"], "manager_ready")
            # Reproduce an interruption after the dependency bundle exists.
            record = provision._read(self.workspace, self.ctx, self.host, self.runtime)
            provision._write(self.workspace, record, "preparing")
            second = provision.provision(self.cache, self.ctx, self.host, self.runtime, approved=True)
            self.assertEqual(second["phase"], "manager_ready")
            metadata.assert_called_once_with(self.runtime)
            compile_bundle.assert_called_once()
        self.assertEqual((self.live/"version.dll").read_bytes(), b"existing AMDNR")

    def test_explicit_native_hip_is_persisted_and_used(self):
        record = {**provision._binding(self.ctx, self.host, self.runtime),
                  "setup": ["setup", "digest", 1]}
        provision._write(self.workspace, record, "manager_ready")
        source = self.root / "libamdhip64.so.7"
        source.write_bytes(b"\x7fELF fixture")
        with patch.object(provision.prep.launch, "verify"), patch.object(provision.prep.lab, "installed_manager"):
            result = provision.provision(self.cache, self.ctx, self.host, self.runtime, native_hip=source, approved=True)
        self.assertEqual(result["native_hip_source"], str(source))
        self.assertEqual(result["native_hip_override"], str(source))

    def test_import_drive_reuses_verified_local_cache_without_scanning(self):
        nr = provision.prep.nr
        source = self.root / nr.MODEL_NAME
        source.write_bytes(b"MZ" + b"owned NR fixture" * 40)
        with patch.object(nr, "inspect_pe", return_value={"architecture": "x86_64", "file_version": "310.9.16.0"}), patch.object(nr, "find_in_installed_steam_games", side_effect=AssertionError("cache should be reused")):
            cached = nr.prepare(source, self.cache / "neuralhub-nr-input")
            source.unlink()
            result = provision.prepare_import_drive(self.cache, self.workspace)
            self.assertTrue(result["import_ready"])
            self.assertEqual(result["import_path"], provision.IMPORT_WINDOWS)
            self.assertEqual(result["model_version"], "310.9.16.0")
            drive = self.workspace / provision.prep.lab.LAB_NAME / "compatdata/pfx/dosdevices/s:"
            self.assertTrue(drive.is_symlink())
            self.assertEqual(drive.resolve(), self.workspace / provision.IMPORT)
            self.assertEqual([p.name for p in drive.iterdir()], [nr.MODEL_NAME])
            self.assertEqual((drive / nr.MODEL_NAME).read_bytes(), (Path(cached["location"]) / nr.MODEL_NAME).read_bytes())
            self.assertNotEqual((drive / nr.MODEL_NAME).stat().st_ino, (Path(cached["location"]) / nr.MODEL_NAME).stat().st_ino)
            fallback = self.workspace / provision.prep.lab.LAB_NAME / "compatdata/pfx/drive_c/AMDNR-Import" / nr.MODEL_NAME
            self.assertEqual(fallback.read_bytes(), (drive / nr.MODEL_NAME).read_bytes())
            self.assertTrue(provision.prepare_import_drive(self.cache, self.workspace)["import_ready"])
        self.assertEqual((self.live/"version.dll").read_bytes(), b"existing AMDNR")

    def test_import_drive_reuses_previous_prepared_payload_model(self):
        nr = provision.prep.nr
        previous = self.cache / "neuralhub-game" / "old-preparation"
        data = b"MZ" + b"owned NR fixture" * 40
        digest = hashlib.sha256(data).hexdigest()
        source = previous / provision.prep.PAYLOAD / "files" / provision.prep.check.PRIVATE / "data" / ("nr-" + digest + ".dll")
        source.parent.mkdir(parents=True)
        source.write_bytes(data)
        provision.files.atomic_json(previous / provision.prep.RECEIPT, {
            "schema": 2, "status": "prepared", "host_version": self.host,
            "runtime_version": self.runtime, "model": {"sha256": digest, "file_version": "310.9.16.0"}})
        with patch.object(nr, "inspect_pe", return_value={"architecture": "x86_64", "file_version": "310.9.16.0"}), patch.object(nr, "find_in_installed_steam_games", side_effect=AssertionError("previous model should be reused")):
            result = provision.prepare_import_drive(self.cache, self.workspace)
            self.assertTrue(result["import_ready"])
            self.assertEqual((self.workspace/provision.IMPORT/nr.MODEL_NAME).read_bytes(), data)
        self.assertEqual(source.read_bytes(), data)

    def test_import_drive_without_owned_model_remains_empty(self):
        result = provision.prepare_import_drive(self.cache, self.workspace)
        self.assertFalse(result["import_ready"])
        self.assertEqual(list((self.workspace/provision.IMPORT).iterdir()), [])

    def test_completion_cannot_assemble_before_manager_session(self):
        with patch.object(provision.prep.initial, "prepare") as assembly:
            with self.assertRaisesRegex(ValueError, "Launch the official manager"):
                provision.complete(self.cache, self.ctx, self.host, self.runtime, approved=True)
            assembly.assert_not_called()
        self.assertEqual((self.live/"version.dll").read_bytes(), b"existing AMDNR")

    def test_manager_close_alone_does_not_count_as_game_deployment(self):
        record = provision._binding(self.ctx, self.host, self.runtime)
        provision._write(self.workspace, record, "manager_closed")
        status = provision.status(self.cache, self.ctx, self.host, self.runtime)
        self.assertFalse(status["stage_verified"])
        self.assertIn("Vendor deployment not verified", status["error"])
        with self.assertRaisesRegex(ValueError, "has not deployed"):
            provision.capture(self.workspace, self.ctx, self.runtime)
        self.assertEqual((self.live/"version.dll").read_bytes(), b"existing AMDNR")

    def test_capture_requires_official_index_and_preserves_its_bytes(self):
        deployed = self.target.parent / "version.dll"
        deployed.write_bytes(b"vendor game hook")
        with patch.object(provision.loader, "loader_files", return_value={"version.dll": deployed}),              patch.object(provision.prep, "_host"):
            with self.assertRaisesRegex(ValueError, "Missing"):
                provision.capture(self.workspace, self.ctx, self.runtime)
            data = self.vendor / "data"
            data.mkdir()
            model = b"vendor imported model"
            digest = hashlib.sha256(model).hexdigest()
            filename = "nr-" + digest + ".dll"
            (data/filename).write_bytes(model)
            index = data/"index.ini"
            original = ("[sr]\nFile=vendor-sr.dll\n\n[nr]\nFile=" + filename + "\nSha256=" + digest.upper() +
                        "\nFileVersion=310.9.16.0\nModels=CC,HT\nVendorMetadata=preserve\n")
            index.write_text(original)
            identity = {"sha256": digest, "file_version": "310.9.16.0", "input": str(data/filename)}
            with patch.object(provision.prep.nr, "verify_host_link_model", return_value=identity):
                vendor, selected, imported_index, evidence = provision.capture(self.workspace, self.ctx, self.runtime)
            self.assertEqual(vendor, self.vendor)
            self.assertEqual(selected, identity)
            self.assertEqual(imported_index.read_text(), original)
            # The exact same index must pass the final private-payload validator.
            private = self.workspace / "assembled" / provision.prep.check.PRIVATE / "data"
            private.mkdir(parents=True)
            (private / filename).write_bytes(model)
            (private / "index.ini").write_bytes(index.read_bytes())
            with patch.object(provision.prep.nr, "verify_host_link_model", return_value=identity):
                provision.prep.initial.verify_payload_model(private.parent.parent, {"schema": 2}, {"sha256": digest, "file_version": "310.9.16.0"})
                self.assertEqual((private / "index.ini").read_bytes(), index.read_bytes())
                (private / "index.ini").write_text(original.replace(digest.upper(), "0" * 64))
                with self.assertRaisesRegex(ValueError, "sha256 mismatch"):
                    provision.prep.initial.verify_payload_model(private.parent.parent, {"schema": 2}, {"sha256": digest, "file_version": "310.9.16.0"})
            self.assertEqual(evidence["model_index"], hashlib.sha256(original.encode()).hexdigest())
        self.assertEqual((self.live/"version.dll").read_bytes(), b"existing AMDNR")

    def test_phase_persists_and_is_bound_to_game(self):
        record = provision._binding(self.ctx, self.host, self.runtime)
        provision._write(self.workspace, record, "manager_ready")
        result = provision.status(self.cache, self.ctx, self.host, self.runtime)
        self.assertEqual(result["phase"], "manager_ready")
        self.assertEqual(result["deployment_target"], str(self.target))
        self.assertEqual(result["deployment_windows"], "C:\\AMDNR-Game\\" + self.target.name)
        other = SimpleNamespace(executable=self.live/"Other.exe", appid="456", proton=self.ctx.proton)
        with self.assertRaisesRegex(ValueError, "different game"):
            provision._read(self.workspace, other, self.host, self.runtime)

    def test_completed_workspace_can_repeat_install_and_manager_launch(self):
        record = {**provision._binding(self.ctx, self.host, self.runtime),
                  "setup": ["setup", "digest", 1]}
        provision._write(self.workspace, record, "prepared")
        with patch.object(provision.prep.launch, "verify"), patch.object(provision.prep.lab, "installed_manager"), patch.object(provision.prep.linux, "prepare") as compile_bundle:
            result = provision.provision(self.cache, self.ctx, self.host, self.runtime, approved=True)
            self.assertEqual(result["phase"], "prepared")
            compile_bundle.assert_not_called()
        with patch.object(provision.prep.lab, "run_installed_manager",
                          return_value={"status": "vendor_manager_exited"}):
            result = provision.launch_manager(self.cache, self.ctx, self.host, self.runtime, approved=True)
        self.assertEqual(result["phase"], "manager_closed")
        self.assertEqual((self.live/"version.dll").read_bytes(), b"existing AMDNR")

    def test_changed_game_invalidates_staging_without_deleting_model(self):
        record = provision._binding(self.ctx, self.host, self.runtime)
        provision._write(self.workspace, record, "prepared")
        loader = self.target.parent / "version.dll"
        loader.write_bytes(b"old staging loader")
        self.exe.write_bytes(b"new game executable")
        self.assertEqual(provision.status(self.cache, self.ctx, self.host, self.runtime)["phase"], "staging_stale")
        with self.assertRaisesRegex(ValueError, "Staging executable"):
            provision.complete(self.cache, self.ctx, self.host, self.runtime, approved=True)
        self.assertTrue(provision._refresh_stage(self.workspace, self.ctx))
        self.assertEqual(self.target.read_bytes(), self.exe.read_bytes())
        self.assertFalse(loader.exists())
        self.assertTrue(any(p.joinpath(provision.STAGE, "version.dll").is_file()
                            for p in self.workspace.glob("retired-game-stage-*")))
        self.assertTrue(self.vendor.is_dir())

    def test_gpu_smoke_uses_exact_bundle_and_preserves_game(self):
        from tools import neuralhub09_hip_kernel_smoke as smoke
        self.ctx.client = self.root / "Steam"
        record = provision._binding(self.ctx, self.host, self.runtime)
        provision._write(self.workspace, record, "manager_ready")
        with patch.object(provision.prep.launch, "verify") as verify, \
                patch.object(smoke, "probe", return_value={"passed": True, "gpu_arch": "gfx1030"}) as probe:
            report = provision.gpu_smoke(self.cache, self.ctx, self.host, self.runtime, approved=True)
        self.assertTrue(report["passed"])
        verify.assert_called_once_with(self.workspace/provision.prep.LINUX_BUNDLE, self.ctx.proton)
        self.assertEqual(probe.call_args.kwargs["linux_bundle"], self.workspace/provision.prep.LINUX_BUNDLE)
        self.assertEqual(probe.call_args.kwargs["steam_client"], self.ctx.client)
        self.assertTrue(provision.status(self.cache, self.ctx, self.host, self.runtime)["gpu_smoke"]["passed"])
        self.assertEqual((self.live/"version.dll").read_bytes(), b"existing AMDNR")

    def test_manager_launch_keeps_workflow_pending_until_completion(self):
        record = {**provision._binding(self.ctx, self.host, self.runtime),
                  "setup": ["setup", "digest", 1]}
        provision._write(self.workspace, record, "manager_ready")
        with patch.object(provision.prep.lab, "run_installed_manager",
                          return_value={"status": "vendor_manager_exited"}) as manager:
            result = provision.launch_manager(self.cache, self.ctx, self.host, self.runtime, approved=True)
        self.assertEqual(result["phase"], "manager_closed")
        self.assertEqual(manager.call_args.kwargs["deployment_target"], self.target)
        self.assertEqual(manager.call_args.kwargs["wine_bundle"], self.workspace/provision.prep.LINUX_BUNDLE)
        self.assertEqual(manager.call_args.kwargs["import_folder"], self.workspace/provision.IMPORT)
        self.assertEqual((self.live/"version.dll").read_bytes(), b"existing AMDNR")


if __name__ == "__main__":
    unittest.main()
