"""Exercise the normal CLI/installer dispatch with hermetic fake downloads and Wine."""
from pathlib import Path
import contextlib
import io
import json
from types import SimpleNamespace
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amdnr_launcher as cli
import community_bridge as bridge
import neuralhub_game as modern
import neuralhub_steam as steam
import neuralhub_transition as transition


class RoutingTests(unittest.TestCase):
    def enterContext(self, manager):
        # unittest added enterContext in Python 3.11; CI also covers 3.10.
        try_enter = manager.__enter__()
        self.addCleanup(manager.__exit__, None, None, None)
        return try_enter

    def setUp(self):
        work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cache = work / "cache"
        self.enterContext(patch.object(bridge, "cache_dir", return_value=self.cache))
        self.root = work / "game"
        self.root.mkdir()
        self.exe = self.root / "game.exe"
        self.exe.write_bytes(b"not a real executable")
        self.host = bridge.DEFAULT_HOST_VERSION
        self.ctx = SimpleNamespace(executable=self.exe, appid="12345", client=work / "Steam",
                                   proton=work / "proton", guard=lambda: None)

    def test_normal_install_routes_boundary_and_future_versions(self):
        self.enterContext(patch.object(steam, "resolve", return_value=self.ctx))
        prep = self.enterContext(patch.object(modern, "prepare", return_value={"example": True}))
        install = self.enterContext(patch.object(modern, "install", return_value={"installed": True}))
        legacy = self.enterContext(patch.object(bridge, "_install_legacy", return_value={"legacy": True}))
        for version in ("lmxxf", "0.6.0"):
            self.assertTrue(bridge.install(self.exe, True, version)["legacy"])
        self.assertEqual(legacy.call_count, 2)
        for version in ("0.6.1", "0.7.0", "0.8.0", "0.9.0", "0.10.0", "2.0.0"):
            with self.subTest(version=version):
                self.assertTrue(bridge.install(self.exe, True, version)["installed"])
                install.assert_called_with(self.ctx, self.host, version, {"example": True})
                prep.assert_called_with(self.cache, self.ctx, self.host, version,
                                        model=None, compiler=None, approved=True)
        self.assertEqual(legacy.call_count, 2)
        with self.assertRaisesRegex(ValueError, "dedicated HIP7"):
            bridge.install(self.exe, True, "0.9.0", experimental_hip7=True)

    def test_neuralhub_preparation_failure_never_falls_back(self):
        self.enterContext(patch.object(steam, "resolve", return_value=self.ctx))
        self.enterContext(patch.object(modern, "prepare", side_effect=ValueError("Missing hipMemset2DAsync")))
        install = self.enterContext(patch.object(modern, "install"))
        legacy = self.enterContext(patch.object(bridge, "_install_legacy"))
        with self.assertRaisesRegex(ValueError, "hipMemset2DAsync"):
            bridge.install(self.exe, True, "0.9.0")
        self.assertFalse(install.called)
        self.assertFalse(legacy.called)
        self.assertEqual(list(self.root.iterdir()), [self.exe])

    def test_legacy_and_neuralhub_updates_dispatch_independently(self):
        switch = self.enterContext(patch.object(transition, "switch", return_value={"modern_switch": True}))
        legacy = self.enterContext(patch.object(bridge, "_switch_legacy", return_value={"legacy": True}))
        self.assertTrue(bridge.switch_version(self.exe, True, "0.6.0")["legacy"])
        self.assertTrue(bridge.switch_version(self.exe, True, "0.10.0")["modern_switch"])
        with patch.object(modern, "active", return_value=True):
            self.assertTrue(bridge.switch_version(self.exe, True, "lmxxf")["modern_switch"])
            self.assertTrue(bridge.switch_version(self.exe, True, "0.9.0")["modern_switch"])
        self.assertEqual(switch.call_count, 3)
        self.assertEqual(legacy.call_count, 1)

    def test_cli_accepts_future_runtime_in_setup(self):
        argv = ["amdnr_launcher.py", "--exe", str(self.exe), "--bridge-install", "--approve-bridge-install",
                "--bridge-runtime", "0.10.0", "--bridge-proton", str(self.ctx.proton)]
        result = {"installed": True, "selected_runtime": "0.10.0", "rendering_verified": False}
        with patch.object(bridge, "install", return_value=result) as install, patch.object(sys, "argv", argv), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli.main(), 0)
        self.assertEqual(json.loads(output.getvalue()), result)
        self.assertEqual(install.call_args.args, (self.exe, True, "0.10.0"))
        self.assertEqual(install.call_args.kwargs["proton"], self.ctx.proton)

    def test_install_assembles_verified_deployable_tree_not_receipt_directory(self):
        import hashlib
        from tools import neuralhub09_cabinet_transaction as cabinet
        from tools import neuralhub09_installed_wrapper as wrapper
        from tools import neuralhub09_runtime_payload as composite
        payload = self.cache / "payload-v3"
        files = payload / "files"
        files.mkdir(parents=True)
        content = b"verified-game-content"
        license_content = b"verified-host-license"
        (files / "version.dll").write_bytes(content)
        (files / "LICENSE").write_bytes(license_content)
        hashes = {"version.dll": hashlib.sha256(content).hexdigest(),
                  "LICENSE": hashlib.sha256(license_content).hexdigest()}
        addon = {"WrongGPU.zip": {"files": {"wronggpu.dll": "b" * 64},
                                  "replaced": {"LICENSE": {
                                      "sha256": "c" * 64,
                                      "original_sha256": hashes["LICENSE"]}}}}
        self.ctx.prefix = self.cache / "prefix"
        assets = {"payload": str(payload), "linux_bundle": str(self.cache / "linux"),
                  "hashes": hashes, "workspace": str(self.cache)}

        def check_assembled(root, **kwargs):
            self.assertEqual((root / "version.dll").read_bytes(), content)
            self.assertFalse((root / "LICENSE").exists())
            self.assertEqual(kwargs["host_manifest"], hashes)
            self.assertFalse((root / "files").exists())
            raise ValueError("stop before live transaction")

        with patch.object(composite, "verify", return_value=(files, hashes)) as verify, \
                patch.object(cabinet, "sources_for", return_value={}), \
                patch.object(cli, "_component_records", return_value=addon), \
                patch.object(cli, "installed_components", return_value=[
                    {"asset": "WrongGPU.zip", "modified": []}]), \
                patch.object(wrapper, "stage", side_effect=check_assembled):
            with self.assertRaisesRegex(ValueError, "stop before live"):
                modern.install(self.ctx, self.host, "0.9.0", assets)
        verify.assert_called_once_with(payload)


    def test_conflicting_addon_preflight_never_removes_files(self):
        records = {"overlap.zip": {"files": {"LICENSE": "old"}, "replaced": {}}}
        with patch.object(cli, "_component_records", return_value=records), \
                patch.object(cli, "installed_components", return_value=[
                    {"asset": "overlap.zip", "modified": []}]), \
                patch.object(cli, "remove_component") as remove:
            with self.assertRaisesRegex(ValueError, "overlap.zip"):
                modern.require_no_overlapping_addons(self.exe, {"LICENSE": "a" * 64})
            self.assertEqual(modern.require_no_overlapping_addons(
                self.exe, {"unrelated": "b" * 64}), set())
            remove.assert_not_called()

    def test_verified_addon_overlay_survives_matching_payload_base_file(self):
        record = {"files": {"wronggpu.dll": "b" * 64},
                  "replaced": {"LICENSE": {
                      "sha256": "c" * 64, "original_sha256": "a" * 64}}}
        with patch.object(cli, "_component_records", return_value={"WrongGPU.zip": record}), \
                patch.object(cli, "installed_components", return_value=[
                    {"asset": "WrongGPU.zip", "modified": []}]):
            self.assertEqual(modern.require_no_overlapping_addons(
                self.exe, {"LICENSE": "a" * 64}), {"license"})
            with self.assertRaisesRegex(ValueError, "WrongGPU.zip"):
                modern.require_no_overlapping_addons(self.exe, {"LICENSE": "d" * 64})

    def test_component_overlay_is_only_preserved_when_unmodified_and_unique(self):
        record = {"files": {"wronggpu.dll": "b" * 64},
                  "replaced": {"LICENSE": {
                      "sha256": "c" * 64, "original_sha256": "a" * 64}}}
        with patch.object(cli, "_component_records", return_value={"WrongGPU.zip": record}), \
                patch.object(cli, "installed_components", return_value=[
                    {"asset": "WrongGPU.zip", "modified": ["wronggpu.dll"]}]):
            with self.assertRaisesRegex(ValueError, "WrongGPU.zip"):
                modern.require_no_overlapping_addons(self.exe, {"LICENSE": "a" * 64})
        duplicate = {"Another.zip": {"files": {}, "replaced": {"LICENSE": {
            "sha256": "e" * 64, "original_sha256": "a" * 64}}}}
        with patch.object(cli, "_component_records", return_value={
            "WrongGPU.zip": record, **duplicate}), \
                patch.object(cli, "installed_components", return_value=[
                    {"asset": "WrongGPU.zip", "modified": []},
                    {"asset": "Another.zip", "modified": []}]):
            with self.assertRaisesRegex(ValueError, "Another.zip"):
                modern.require_no_overlapping_addons(self.exe, {"LICENSE": "a" * 64})


    def test_live_payload_integrity_checks_private_host_and_allows_config_edits(self):
        import hashlib
        from tools import neuralhub09_managed_game as game
        host = self.root / modern.check.PRIVATE / "neuralhub_host.dll"
        host.parent.mkdir()
        host.write_bytes(b"host")
        cfg = self.root / "OptiScaler.ini"
        cfg.write_bytes(b"config")
        record = {"game_identity": game.identity(self.root),
                  "hashes": {p.relative_to(self.root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                             for p in (host, cfg)}}
        self.assertEqual(modern.verify_live_payload(self.root, record), [])
        cfg.write_bytes(b"edited")
        self.assertEqual(modern.verify_live_payload(self.root, record, allow_config_edits=True), ["OptiScaler.ini"])
        host.unlink()
        with self.assertRaisesRegex(ValueError, "neuralhub_host.dll"):
            modern.verify_live_payload(self.root, record, allow_config_edits=True)

    def test_live_payload_accepts_verified_component_replacement_and_restoration(self):
        import hashlib
        import zipfile
        from tools import neuralhub09_managed_game as game

        license_file = self.root / "LICENSE"
        host_file = self.root / modern.check.PRIVATE / "neuralhub_host.dll"
        host_file.parent.mkdir()
        license_file.write_bytes(b"Daniel host license")
        host_file.write_bytes(b"verified host")
        record = {"game_identity": game.identity(self.root),
                  "hashes": {path.relative_to(self.root).as_posix():
                             hashlib.sha256(path.read_bytes()).hexdigest()
                             for path in (license_file, host_file)},
                  "metadata": {"executable": str(self.exe)}}
        tag, asset = "Alpha0.3.5.8.30", "AMDNR-WrongGPU-test.zip"
        cache = self.cache / tag
        cache.mkdir(parents=True)
        archive = cache / asset
        with zipfile.ZipFile(archive, "w") as stream:
            stream.writestr("LICENSE", b"WrongGPU add-on license")
            stream.writestr("wronggpu.dll", b"WrongGPU payload")

        with (patch.dict("os.environ", {"XDG_STATE_HOME": str(self.cache / "state")}),
              patch.object(cli, "download_release", return_value=archive),
              patch.object(cli, "_release_cache_dir", return_value=self.cache)):
            cli.install_component(self.exe, tag, asset, replace_conflicts=True)
            self.assertEqual(modern.require_no_overlapping_addons(
                self.exe, record["hashes"]), {"license"})
            self.assertEqual(license_file.read_bytes(), b"WrongGPU add-on license")
            self.assertEqual(cli.installed_components(self.exe)[0]["modified"], [])

            self.assertEqual(modern.verify_live_payload(self.root, record), [])
            self.assertEqual(cli.installed_components(self.exe)[0]["modified"], [])

            license_file.write_bytes(b"untracked edit")
            with self.assertRaisesRegex(ValueError, asset):
                modern.require_no_overlapping_addons(self.exe, record["hashes"])
            with self.assertRaisesRegex(ValueError, "LICENSE"):
                modern.verify_live_payload(self.root, record)
            license_file.write_bytes(b"WrongGPU add-on license")

            cli.remove_component(self.exe, asset)
            self.assertEqual(license_file.read_bytes(), b"Daniel host license")
            self.assertFalse((self.root / "wronggpu.dll").exists())
            self.assertEqual(modern.verify_live_payload(self.root, record), [])

    def test_missing_legacy_rollback_is_prepared_before_game_mutation(self):
        import neuralhub_prepare
        choice = {"host": self.host, "runtime": "lmxxf", "proxy": "winmm.dll"}
        compiler = self.root / "d3dcompiler_47.dll"
        package = self.cache / "package"
        package.mkdir(parents=True)
        (package / "old").write_bytes(b"retained")
        with patch.object(bridge, "prepared_path", return_value=package), \
                patch.object(bridge, "package_is_ready", return_value=False), \
                patch.object(neuralhub_prepare, "_compiler", return_value=compiler), \
                patch.object(bridge, "prepare") as prepare:
            transition._ensure_legacy_rollback(self.exe, choice)
        prepare.assert_called_once_with(compiler, "lmxxf", self.host, experimental_hip7=False)
        self.assertFalse(package.exists())
        self.assertTrue(any(p.joinpath("package", "old").is_file() for p in self.cache.glob("retired-rollback-*")))
        self.assertEqual(self.exe.read_bytes(), b"not a real executable")

    def test_guard_rejects_replaced_prefix_at_same_path(self):
        prefix = self.cache / "pfx"
        prefix.mkdir(parents=True)
        ctx = steam.SteamGame(self.exe, "12345", prefix, self.root, self.ctx.proton,
                              (), steam._identity(self.exe, prefix))
        with patch.object(steam.game, "guard", return_value=(self.exe, prefix)):
            ctx.guard()
            prefix.rename(prefix.with_name("old-prefix"))
            prefix.mkdir()
            with self.assertRaisesRegex(ValueError, "was replaced"):
                ctx.guard()

    def test_configuration_disabled_is_reported_without_forcing_preferences(self):
        cfg = self.root / "OptiScaler.ini"
        cfg.write_text("[DLSS]\nNeuralHubEnabled=false\nNeuralHubNrSelected=true\nNeuralHubNrEnabled=true\n[DlssNr]\nNrBackend=daniel\n")
        warnings = modern.configuration_warnings(self.root)
        self.assertEqual(len(warnings), 1)
        self.assertIn("NeuralHubEnabled=false", warnings[0])
        self.assertIn("NeuralHubEnabled=false", cfg.read_text())


    def test_nr_disabled_at_startup_is_not_reported_as_missing_payload(self):
        cfg = self.root / "OptiScaler.ini"
        original = ("[DLSS]\nNeuralHubEnabled=true\nNeuralHubNrSelected=true\n"
                    "NeuralHubNrEnabled=false\n[DlssNr]\nNrBackend=daniel\n")
        cfg.write_text(original)
        warnings = modern.configuration_warnings(self.root)
        self.assertEqual(len(warnings), 1)
        self.assertIn("disabled at startup", warnings[0])
        self.assertIn("not mean the Daniel payload is missing", warnings[0])
        self.assertEqual(cfg.read_text(), original)

    def test_subnautica_upscaler_mismatch_is_reported_without_editing_settings(self):
        prefix = self.root / "prefix"
        settings = prefix / modern.SUBNAUTICA2_SETTINGS
        settings.parent.mkdir(parents=True)
        settings.write_text("[/Script/Subnautica2.Settings]\nUpscalingMethod=U_TSR\n")
        warnings = modern.game_upscaler_warnings(prefix, modern.SUBNAUTICA2_APPID)
        self.assertEqual(len(warnings), 1)
        self.assertIn("DLSS", warnings[0])
        self.assertIn("U_TSR", settings.read_text())
        settings.write_text("[/Script/Subnautica2.Settings]\nUpscalingMethod=U_DLSS\n")
        self.assertEqual(modern.game_upscaler_warnings(prefix, modern.SUBNAUTICA2_APPID), [])

    def test_daniel_090_live_disable_notice_requires_restart(self):
        warnings = modern.runtime_warnings("0.9.0")
        self.assertEqual(len(warnings), 1)
        self.assertIn("restart", warnings[0].casefold())
        self.assertEqual(modern.runtime_warnings("0.8.0"), [])

    def test_bridge_status_surfaces_tsr_warning_before_install(self):
        prefix = self.root / "prefix"
        settings = prefix / modern.SUBNAUTICA2_SETTINGS
        settings.parent.mkdir(parents=True)
        settings.write_text("[/Script/Subnautica2.Settings]\nUpscalingMethod=U_TSR\n")
        ctx = SimpleNamespace(prefix=prefix, appid=modern.SUBNAUTICA2_APPID)
        with patch.object(steam, "resolve", return_value=ctx), \
                patch.object(modern, "prepared", return_value=True), \
                patch("neuralhub_provision.status", return_value={}), \
                patch.object(bridge, "game_conflicts", return_value=[]):
            report = bridge.status(self.exe, runtime="0.9.0", host=self.host, appid=ctx.appid)
        self.assertTrue(any("U_TSR" in warning for warning in report["configuration_warnings"]))

    def test_legacy_recovery_uses_backup_and_replace(self):
        choice = {"host": self.host, "runtime": "lmxxf", "proxy": "winmm.dll"}
        with patch.object(bridge, "_install_legacy", return_value={"installed": True}) as install:
            transition._install(self.exe, choice, None)
        self.assertTrue(install.call_args.kwargs["replace_existing"])

    def test_ambiguous_migration_history_retains_all_backup_bytes(self):
        import bridge_migration as migration
        base = self.root / migration.SNAPSHOTS
        for name in ("first", "second"):
            snapshot = base / name
            (snapshot / "original").mkdir(parents=True)
            (snapshot / "original/version.dll").write_text(name)
            (snapshot / migration.MANIFEST).write_text(json.dumps({
                "format": 1, "status": "installed", "root": str(self.root),
                "files": ["version.dll"],
            }))
        retained = migration.retain_ambiguous_history(self.exe)
        self.assertEqual(len(retained), 2)
        self.assertIsNone(migration.latest_installed_snapshot(self.exe))
        for name in ("first", "second"):
            self.assertEqual((base / name / "original/version.dll").read_text(), name)

    def test_new_migration_retires_previous_without_deleting_it(self):
        import bridge_migration as migration
        (self.root / "version.dll").write_text("first")
        first = Path(migration.snapshot_existing(self.exe)["snapshot"])
        migration.mark_installed(first)
        (self.root / "version.dll").write_text("second")
        second = Path(migration.snapshot_existing(self.exe)["snapshot"])
        migration.mark_installed(second)
        self.assertEqual(migration.latest_installed_snapshot(self.exe), second)
        self.assertEqual((first / "original/version.dll").read_text(), "first")
        self.assertEqual((second / "original/version.dll").read_text(), "second")

    def test_neuralhub_replacement_preserves_conflicting_files_and_unrelated_resources(self):
        import hashlib
        from bridge_migration import restore_snapshot
        private = self.root / modern.check.PRIVATE
        private.mkdir()
        (private / "neuralhub_host.dll").write_bytes(b"old host")
        (self.root / "OptiScaler.ini").write_bytes(b"old config")
        (self.root / "dxgi.dll").write_bytes(b"old hook")
        (self.root / "amdnr_lzms.dll").write_bytes(b"old LZMS")
        (self.root / "CABINET.DLL").write_bytes(b"old Cabinet")
        (self.root / "cabinet_original.dll").write_bytes(b"old original")
        (self.root / "AMDHIP64_7.DLL").write_bytes(b"old HIP")
        (self.root / "LICENSE").write_bytes(b"old license")
        (self.root / "unrelated.dat").write_bytes(b"game owned")
        (self.root / "same.txt").write_bytes(b"same")
        hashes = {name: hashlib.sha256(data).hexdigest() for name, data in {
            "version.dll": b"new hook", "OptiScaler.ini": b"new config",
            "LICENSE": b"new license", "same.txt": b"same",
            "amdhip64_7.dll": b"new HIP",
        }.items()}
        backup = modern.backup_install_conflicts(self.exe, hashes)
        snapshot = Path(backup["snapshot"])
        for name, data in {"OptiScaler.ini": b"old config", "dxgi.dll": b"old hook",
                           "LICENSE": b"old license", "amdnr_lzms.dll": b"old LZMS",
                           "CABINET.DLL": b"old Cabinet", "cabinet_original.dll": b"old original",
                           "AMDHIP64_7.DLL": b"old HIP",
                           modern.check.PRIVATE + "/neuralhub_host.dll": b"old host"}.items():
            self.assertFalse((self.root / name).exists())
            self.assertEqual((snapshot / "original" / name).read_bytes(), data)
        self.assertEqual((self.root / "unrelated.dat").read_bytes(), b"game owned")
        self.assertEqual((self.root / "same.txt").read_bytes(), b"same")
        self.assertFalse(restore_snapshot(snapshot)["blocked"])
        self.assertEqual((self.root / "OptiScaler.ini").read_bytes(), b"old config")
        self.assertEqual((self.root / "amdnr_lzms.dll").read_bytes(), b"old LZMS")
        self.assertEqual((self.root / "CABINET.DLL").read_bytes(), b"old Cabinet")
        self.assertEqual((self.root / "cabinet_original.dll").read_bytes(), b"old original")
        self.assertEqual((self.root / "AMDHIP64_7.DLL").read_bytes(), b"old HIP")

    def test_force_remove_abandons_switch_instead_of_reinstalling(self):
        switch = self.root / transition.MARKER
        switch.write_text("broken switch journal")
        (self.root / "unrelated.dat").write_bytes(b"game data")
        with patch.object(modern, "active", return_value=True), patch.object(modern, "restore", return_value={"removed": True}) as restore, patch.object(transition, "recover") as recover:
            result = bridge.remove(self.exe, True, restore_previous=False, force=True)
        restore.assert_called_once_with(self.exe, force=True)
        recover.assert_not_called()
        self.assertTrue(result["removed"])
        self.assertFalse(switch.exists())
        self.assertEqual(Path(result["abandoned_switch"]).read_text(), "broken switch journal")
        self.assertEqual((self.root / "unrelated.dat").read_bytes(), b"game data")

    def test_force_remove_continues_after_addon_failure(self):
        with patch.object(cli, "_component_records", return_value={"broken.zip": {}}), patch.object(cli, "remove_component", side_effect=ValueError("broken addon")), patch.object(modern, "active", return_value=True), patch.object(modern, "restore", return_value={"removed": True}) as restore:
            result = bridge.remove(self.exe, True, restore_previous=False, force=True)
        restore.assert_called_once_with(self.exe, force=True)
        self.assertTrue(result["partial"])
        self.assertIn("broken addon", result["issues"][0])


    def test_interrupted_neuralhub_switch_preserves_modified_managed_files(self):
        old = {"host": self.host, "runtime": "0.9.0", "proxy": "version.dll"}
        target = {"host": self.host, "runtime": "0.10.0", "proxy": "version.dll"}
        stat = self.root.stat()
        journal = {"schema": 1, "executable": str(self.exe),
                   "root_identity": [stat.st_dev, stat.st_ino], "old": old, "target": target}
        transition._save(self.exe, journal, "removing")
        installed = {"community_installed": True, "installed_host_version": self.host,
                     "installed_runtime": "0.9.0"}
        with patch.object(bridge, "status", return_value=installed), \
                patch.object(transition, "_source", return_value="verified old assets") as load, \
                patch.object(transition, "_install") as install, \
                patch.object(modern, "restore", return_value={"removed": True}) as restore:
            result = transition.recover(self.exe, journal)
        load.assert_called_once_with(self.exe, old)
        restore.assert_called_once_with(self.exe, force=True)
        install.assert_called_once_with(self.exe, old, "verified old assets")
        self.assertTrue(result["recovered"])
        self.assertIsNone(transition.pending_switch(self.exe))


    def test_interrupted_switch_restores_old_runtime(self):
        old = {"host": self.host, "runtime": "lmxxf", "proxy": "winmm.dll"}
        new = {"host": self.host, "runtime": "0.9.0", "proxy": "version.dll"}
        stat = self.root.stat()
        journal = {"schema": 1, "executable": str(self.exe), "root_identity": [stat.st_dev, stat.st_ino],
                   "old": old, "target": new}
        transition._save(self.exe, journal, "installing")
        with patch.object(bridge, "status", return_value={"community_installed": False}), \
                patch.object(transition, "_source", return_value="verified old assets") as load, \
                patch.object(transition, "_install") as install:
            result = bridge.recover_migration(self.exe, True)
        load.assert_called_once_with(self.exe, old)
        install.assert_called_once_with(self.exe, old, "verified old assets")
        self.assertTrue(result["recovered"])
        self.assertIsNone(transition.pending_switch(self.exe))

    def test_residual_launch_log_is_not_a_legacy_installation(self):
        sub = self.root / "amdnr-linux"
        sub.mkdir()
        (sub / "launch.log").write_text("previous session")
        self.assertEqual(bridge.game_conflicts(self.exe), [])
        (sub / "launch.py").write_text("unknown wrapper")
        self.assertTrue(bridge.game_conflicts(self.exe))

    def test_steam_uses_internal_tool_name_not_picked_newest(self):
        root = self.root / "Steam"
        conf = root / "config"
        conf.mkdir(parents=True)
        conf.joinpath("config.vdf").write_text('''"InstallConfigStore" { "Software" { "Valve" { "Steam" {
          "CompatToolMapping" { "123" { "name" "own-tool-id" } "0" { "name" "default" } }
        } } } }''')
        tool = root / "compatibilitytools.d/Proton Different Display Name"
        tool.mkdir(parents=True)
        tool.joinpath("compatibilitytool.vdf").write_text('''"compatibilitytools" {
          "compat_tools" { "own-tool-id" { "install_path" "." } } }''')
        runner = tool / "proton"
        runner.touch(mode=0o700)
        self.assertEqual(steam._mapped_proton(root, "123", []), runner)
        with self.assertRaisesRegex(ValueError, "no unique"):
            steam._mapped_proton(root, "124", [])


if __name__ == "__main__":
    unittest.main()
