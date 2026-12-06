"""Read-only activation tests using a disposable game, Wine prefix and runner."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tools import neuralhub09_installed_wrapper as wrapper
from tools import neuralhub09_launch_options as launch
from tools import neuralhub09_wrapper_runtime as runtime


class InstalledWrapperTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix="amdnr-activation-")
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.game = self.root / "Game with spaces"
        self.game.mkdir()
        self.exe = self.game / "Example Game.exe"
        self.exe.write_bytes(b"game")
        self.prefix = self.root / "compatdata" / "123" / "pfx"
        self.system = self.prefix / "drive_c/windows/system32"
        self.system.mkdir(parents=True)
        self.registry = self.prefix / "user.reg"
        self.scoped = '[Software\\\\Wine\\\\AppDefaults\\\\Example Game.exe\\\\DllOverrides] 123\n'
        self.registry.write_text('WINE REGISTRY Version 2\n' + self.scoped + '"cabinet"="native,builtin"\n')
        self.proton = self.root / "Test Proton" / "proton"
        self.proton.parent.mkdir()
        self.proton.write_text('#!/usr/bin/env python3\nimport json, os, sys\n'
                               'print(json.dumps({"argv": sys.argv[1:], "env": dict(os.environ)}))\n')
        self.proton.chmod(0o755)
        self.scratch = self.root / "staged"
        self.scratch.mkdir()
        for name in ("version.dll", "d3d12.dll", "d3d12core.dll"):
            (self.scratch / name).write_bytes(name.encode())
        self.bundle = self.root / "bundle"
        self.inventory = {}
        for name in launch.REQUIRED | {"hip/native-libs/libaux.so.1", "cabinet/native-libs/libwim.so.15"}:
            path = self.bundle / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"stub:" + path.name.encode())
            self.inventory[name] = runtime.digest(path)
        self.receipt = self.bundle / "linux-compatibility.json"
        self.receipt.write_text(json.dumps({"status": "compatibility_bundle_prepared",
                                            "proton": str(self.proton), "files": self.inventory}))
        self.original_cabinet = self.proton.parent / "files/lib/wine/x86_64-windows/cabinet.dll"
        self.original_cabinet.parent.mkdir(parents=True)
        shutil.copyfile(self.bundle / "cabinet/cabinet_original.dll", self.original_cabinet)
        with patch.object(launch.cabinet, "ORIGINAL_SHA", runtime.digest(self.original_cabinet)):
            self.hashes = wrapper.stage(self.scratch, executable=self.exe, prefix=self.prefix,
                                        proton=self.proton, bundle=self.bundle, proxy="version.dll")
        shutil.copytree(self.scratch, self.game, dirs_exist_ok=True)
        for name in runtime.PREFIX_CABINET:
            shutil.copyfile(self.bundle / "cabinet" / name, self.system / name)
        shutil.copyfile(self.bundle / runtime.HIP_PE, self.system / runtime.HIP_DLL)
        self.installed = self.game / wrapper.WRAPPER

    def test_staged_paths_and_hashes_match_verified_game(self):
        self.assertEqual(set(self.hashes), {runtime.HIP_DLL} | {p.relative_to(self.game).as_posix()
                                          for p in self.installed.rglob("*") if p.is_file()})
        self.assertEqual((self.game / runtime.HIP_DLL).read_bytes(),
                         (self.installed / runtime.HIP_PE).read_bytes())
        for name, sha in self.hashes.items():
            self.assertEqual(runtime.digest(self.game / name), sha)
        record = wrapper.verify_installed(self.game)
        self.assertEqual(record["executable"], str(self.exe))
        self.assertFalse((self.installed / "cabinet/cabinet.dll").exists())
        self.assertFalse((self.game / "cabinet.dll").exists())
        self.assertTrue(os.access(self.installed / "run.sh", os.X_OK))

    def test_schema3_verifies_host_and_model_without_rejecting_user_config_edits(self):
        private = runtime.HOST_PRIVATE
        model = private + "/data/nr-" + "0" * 64 + ".dll"
        names = runtime.HOST_CONFIGS | {private + "/neuralhub_host.dll", private + "/data/index.ini", model}
        host_files = {}
        for name in names:
            path = self.game / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(name.encode())
            host_files[name] = runtime.digest(path)
        activation = self.installed / runtime.RECEIPT
        record = json.loads(activation.read_text())
        record.update(schema=3, host_files=host_files)
        activation.write_text(json.dumps(record))
        self.assertEqual(wrapper.verify_installed(self.game)["schema"], 3)
        (self.game / "OptiScaler.ini").write_bytes(b"user preferences")
        wrapper.verify_installed(self.game)
        (self.game / model).unlink()
        with self.assertRaises((ValueError, OSError)):
            wrapper.verify_installed(self.game)


    def test_staged_host_activation_selects_verified_native_compiler(self):
        root = self.root / "Game with native compiler"
        root.mkdir()
        exe = root / "Example Game.exe"
        exe.write_bytes(b"game")
        scratch = self.root / "Native staging"
        scratch.mkdir()
        for name in ("version.dll", "d3d12.dll", "d3d12core.dll", "d3dcompiler_47.dll"):
            (scratch / name).write_bytes(name.encode())

        private = runtime.HOST_PRIVATE
        model = private + "/data/nr-" + "0" * 64 + ".dll"
        names = runtime.HOST_CONFIGS | {
            "d3dcompiler_47.dll",
            private + "/neuralhub_host.dll",
            private + "/data/index.ini",
            model,
        }
        host_manifest = {}
        for name in names:
            path = scratch / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(name.encode())
            host_manifest[name] = runtime.digest(path)

        wrapper.stage(scratch, executable=exe, prefix=self.prefix, proton=self.proton,
                      bundle=self.bundle, proxy="version.dll", host_manifest=host_manifest)
        shutil.copytree(scratch, root, dirs_exist_ok=True)
        record = wrapper.verify_installed(root)
        self.assertEqual(record["host_files"]["d3dcompiler_47.dll"],
                         host_manifest["d3dcompiler_47.dll"])


        original = {"PATH": os.defpath, "WINEDLLOVERRIDES": "MSVCP140=n,b"}
        for enabled in ("false", "true"):
            (root / "OptiScaler.ini").write_text(f"[General]\nEnabled={enabled}\n")
            wrapper.verify_installed(root)
            environment = runtime.launch_environment(
                root, original, "version.dll",
                native_compiler_sha=host_manifest["d3dcompiler_47.dll"],
            )
            overrides = environment["WINEDLLOVERRIDES"].split(";")
            self.assertIn("d3dcompiler_47=n,b", overrides)
            self.assertIn("MSVCP140=n,b", overrides)
        with self.assertRaisesRegex(ValueError, "Conflicting DLL override: d3dcompiler_47"):
            runtime.launch_environment(
                root, {"WINEDLLOVERRIDES": "d3dcompiler_47=b"}, "version.dll",
                native_compiler_sha=host_manifest["d3dcompiler_47.dll"],
            )
        with self.assertRaises((ValueError, OSError)):
            runtime.launch_environment(
                root, original, "version.dll", native_compiler_sha="0" * 64
            )

    def test_transient_s_drive_host_paths_are_migrated_without_other_changes(self):
        private = runtime.HOST_PRIVATE
        host_root = self.game / private
        host_root.mkdir()
        (host_root / "neuralhub_host.dll").write_bytes(b"managed host")
        (host_root / "data").mkdir()
        original = (
            "[General]\nEnabled=false\n"
            "[Libraries]\n"
            "NvngxPath = S:\\common\\Subnautica2\\Subnautica2\\Binaries\\Win64\\"
            "AMDNR-NeuralHub-090\\neuralhub_host.dll\n"
            "NvngxFeaturePath=S:\\common\\Subnautica2\\Subnautica2\\Binaries\\Win64\\"
            "AMDNR-NeuralHub-090\\data\n"
            "NvngxDlssPath=S:\\common\\Subnautica2\\Subnautica2\\Binaries\\Win64\\"
            "AMDNR-NeuralHub-090\\data\n"
            "CustomPath=S:\\user\\custom.dll\n"
        )
        config = self.game / "OptiScaler.ini"
        config.write_text(original)

        self.assertTrue(runtime.normalize_managed_host_paths(self.game))

        updated = config.read_text()
        stable_root = "Z:" + str(self.game).replace("/", "\\")
        self.assertIn(f"NvngxPath = {stable_root}\\{private}\\neuralhub_host.dll", updated)
        self.assertIn(f"NvngxFeaturePath={stable_root}\\{private}\\data", updated)
        self.assertIn(f"NvngxDlssPath={stable_root}\\{private}\\data", updated)
        self.assertIn("[General]\nEnabled=false\n", updated)
        self.assertIn("CustomPath=S:\\user\\custom.dll\n", updated)
        self.assertFalse(runtime.normalize_managed_host_paths(self.game))

    def test_unrelated_s_drive_library_path_is_not_rewritten(self):
        config = self.game / "OptiScaler.ini"
        original = "[Libraries]\nNvngxPath=S:\\other\\neuralhub_host.dll\n"
        config.write_text(original)

        self.assertFalse(runtime.normalize_managed_host_paths(self.game))
        self.assertEqual(config.read_text(), original)

    def test_installed_wrapper_migrates_managed_paths_before_proton_launch(self):
        private = runtime.HOST_PRIVATE
        model = private + "/data/nr-" + "0" * 64 + ".dll"
        names = runtime.HOST_CONFIGS | {
            private + "/neuralhub_host.dll",
            private + "/data/index.ini",
            model,
        }
        config = (
            "[Libraries]\n"
            "NvngxPath=S:\\common\\Subnautica2\\Subnautica2\\Binaries\\Win64\\"
            "AMDNR-NeuralHub-090\\neuralhub_host.dll\n"
            "NvngxFeaturePath=S:\\common\\Subnautica2\\Subnautica2\\Binaries\\Win64\\"
            "AMDNR-NeuralHub-090\\data\n"
            "NvngxDlssPath=S:\\common\\Subnautica2\\Subnautica2\\Binaries\\Win64\\"
            "AMDNR-NeuralHub-090\\data\n"
            "[DlssNr]\nEnabled=false\n"
        )
        host_files = {}
        for name in names:
            path = self.game / name
            path.parent.mkdir(parents=True, exist_ok=True)
            if name == "OptiScaler.ini":
                path.write_text(config)
            else:
                path.write_bytes(name.encode())
            host_files[name] = runtime.digest(path)

        activation = self.installed / runtime.RECEIPT
        record = json.loads(activation.read_text())
        record.update(schema=3, host_files=host_files)
        activation.write_text(json.dumps(record))
        environment = {"PATH": os.defpath,
                       "STEAM_COMPAT_DATA_PATH": str(self.prefix.parent)}
        args = ["waitforexitandrun", str(self.exe)]
        subprocess.run(
            [str(self.installed / "run.sh"), "/usr/bin/env", str(self.proton), *args],
            env=environment, capture_output=True, text=True, timeout=15, check=True,
        )

        updated = (self.game / "OptiScaler.ini").read_text()
        stable_root = "Z:" + str(self.game).replace("/", "\\")
        self.assertIn(f"NvngxPath={stable_root}\\{private}\\neuralhub_host.dll", updated)
        self.assertIn(f"NvngxFeaturePath={stable_root}\\{private}\\data", updated)
        self.assertIn("[DlssNr]\nEnabled=false\n", updated)


    def test_actual_installed_wrapper_exec_preserves_arguments_and_environment(self):
        original = {'PATH': os.defpath, 'STEAM_COMPAT_DATA_PATH': str(self.prefix.parent),
                    'WINEDLLOVERRIDES': 'MSVCP140,*ddraw=n,b;dxgi=n',
                    'WINEDLLPATH': '/user/Wine path', 'LD_LIBRARY_PATH': '/user/library',
                    'LD_PRELOAD': 'libm.so.6', 'VKD3D_DISABLE_EXTENSIONS': 'VK_EXT_mesh_shader'}
        args = ['waitforexitandrun', str(self.exe), '--label=two  spaces', '', 'x;$not_a_command', str(self.proton)]
        process = subprocess.run([str(self.installed / 'run.sh'), '/usr/bin/env', str(self.proton), *args],
                                 env=original, capture_output=True, text=True, timeout=15, check=True)
        result = json.loads(process.stdout)
        self.assertEqual(result['argv'], args)
        env = result['env']
        for name in ('STEAM_COMPAT_DATA_PATH', 'VKD3D_DISABLE_EXTENSIONS'):
            self.assertEqual(env[name], original[name])
        self.assertEqual(env['AMDNR_HIP_LIBRARY'], str(self.installed / runtime.HIP))
        self.assertEqual(env['LD_PRELOAD'], 'libamdnr_signal_guard.so:libm.so.6')
        self.assertEqual(env['LD_LIBRARY_PATH'].split(':'), [str(self.installed / p) for p in (
            'hip/native-libs', 'hip/x86_64-unix', 'cabinet/native-libs')] + ['/user/library'])
        self.assertEqual(env['WINEDLLPATH'].split(':'), [str(self.installed / 'hip'),
                                                        str(self.installed / 'cabinet'), '/user/Wine path'])
        overrides = env['WINEDLLOVERRIDES'].split(';')
        self.assertEqual(overrides[:2], original['WINEDLLOVERRIDES'].split(';'))
        self.assertIn('amdhip64_7=b,n', overrides)
        self.assertIn('version=n,b', overrides)
        self.assertIn('cabinet_original=n,b', overrides)
        self.assertIn('amdnr_lzms=b,n', overrides)
        self.assertFalse(any(o.startswith('cabinet=') for o in overrides))
        self.assertEqual(runtime.launch_environment(self.game, env, 'version.dll'), env)

    def test_conflicting_existing_environment_is_not_overwritten(self):
        for original in ({'AMDNR_HIP_LIBRARY': '/other/hip.so'},
                         {'LD_PRELOAD': '/other/libamdnr_signal_guard.so:libm.so.6'},
                         {'WINEDLLOVERRIDES': 'dxgi=b;msvcp140=n,b'},
                         {'WINEDLLOVERRIDES': 'Cabinet.DLL=n,b'},
                         {'WINEDLLOVERRIDES': 'foo,*AMDHIP64_7.DLL=n,b'}):
            with self.subTest(original=original):
                before = original.copy()
                with self.assertRaises(ValueError):
                    runtime.launch_environment(self.game, original, 'version.dll')
                self.assertEqual(original, before)

    def test_wrong_steam_runner_prefix_or_target_are_blocked(self):
        record = wrapper.verify_installed(self.game)
        env = {'STEAM_COMPAT_DATA_PATH': str(self.prefix.parent)}
        cmd = [str(self.proton), 'waitforexitandrun', str(self.exe)]
        other = self.game / 'Other.exe'
        other.write_bytes(b'other')
        other_pfx = self.root / 'alternate/pfx'
        other_pfx.mkdir(parents=True)
        for argv, environment, want in (
            (cmd, {}, 'Use this wrapper in Steam'),
            (cmd, {'STEAM_COMPAT_DATA_PATH': str(other_pfx.parent)}, 'different Proton prefix'),
            (cmd, {**env, 'WINEPREFIX': str(other_pfx)}, 'different Proton prefix'),
            (['proton', *cmd[1:]], env, 'verified Proton runner'),
            ([str(self.root / 'other/proton'), *cmd], env, 'verified Proton runner'),
            ([cmd[0], 'getnativepath', cmd[2]], env, 'Unsupported Proton invocation'),
            ([*cmd[:2], str(other)], env, 'different game executable'),
        ):
            with self.subTest(argv=argv, env=environment):
                with self.assertRaisesRegex(ValueError, want):
                    runtime.check_command(argv, environment, record)

    def test_steam_bootstrap_for_nested_unreal_executable(self):
        install = self.root / "steamapps/common/Subnautica2"
        actual = install / "Subnautica2/Binaries/Win64/Subnautica2-Win64-Shipping.exe"
        actual.parent.mkdir(parents=True)
        actual.write_bytes(b"game")
        bootstrap = install / "Subnautica2.exe"
        bootstrap.write_bytes(b"bootstrap")
        record = {"executable": str(actual), "prefix": str(self.prefix), "proton": str(self.proton)}
        env = {"STEAM_COMPAT_DATA_PATH": str(self.prefix.parent)}
        cmd = ["/usr/bin/env", str(self.proton), "waitforexitandrun", str(bootstrap), "--original-argument"]
        runtime.check_command(cmd, env, record)
        self.assertEqual(cmd[-2:], [str(bootstrap), "--original-argument"])
        unrelated = install.parent / "OtherGame/OtherGame.exe"
        unrelated.parent.mkdir()
        unrelated.write_bytes(b"other game")
        with self.assertRaisesRegex(ValueError, "different game executable"):
            runtime.check_command([*cmd[:3], str(unrelated)], env, record)
        alias = install / "outside.exe"
        alias.symlink_to(unrelated)
        with self.assertRaisesRegex(ValueError, "different game executable"):
            runtime.check_command([*cmd[:3], str(alias)], env, record)

    def test_startup_error_is_written_to_wrapper_log(self):
        env = {"PATH": os.defpath, "STEAM_COMPAT_DATA_PATH": str(self.prefix.parent)}
        other = self.game / "Other.exe"
        other.write_bytes(b"other")
        process = subprocess.run([str(self.installed / "run.sh"), str(self.proton), "run", str(other)],
                                 env=env, capture_output=True, text=True, timeout=15)
        self.assertNotEqual(process.returncode, 0)
        self.assertIn("different game executable", process.stderr)
        log = (self.installed / "launch.log").read_text()
        self.assertIn("AMDNR NeuralHub launch blocked:", log)
        self.assertIn(str(other), log)

    def test_tampering_with_bridge_cabinet_game_or_runner_blocks_activation(self):
        for path in (self.installed / runtime.HIP, self.installed / 'hip/x86_64-unix/amdhip64_7.so',
                     self.installed / 'cabinet/x86_64-unix/amdnr_lzms.so', self.game / 'version.dll',
                     self.system / 'amdnr_lzms.dll', self.proton, self.original_cabinet,
                     self.installed / 'launch.py'):
            with self.subTest(path=path):
                original = path.read_bytes()
                path.write_bytes(b'modified')
                with self.assertRaisesRegex(ValueError, 'Changed activation file'):
                    wrapper.verify_installed(self.game)
                path.write_bytes(original)

    def test_untracked_loader_file_and_missing_scope_block_activation(self):
        unknown = self.installed / 'hip/x86_64-windows/foreign.dll'
        unknown.write_bytes(b'other')
        with self.assertRaisesRegex(ValueError, 'untracked game-local'):
            wrapper.verify_installed(self.game)
        unknown.unlink()
        for text, reason in (
            (self.scoped.replace('Example Game', 'Other Game') + '"cabinet"="native,builtin"\n',
             'executable-scoped Cabinet'),
            (self.scoped + '"cabinet"="builtin"\n', 'executable-scoped Cabinet'),
            (self.scoped + '"cabinet"="native,builtin"\n' + self.scoped, 'Duplicate Cabinet'),
            (self.scoped + '"cabinet"="native,builtin"\n[Software\\\\Wine\\\\DllOverrides] 123\n'
                           '"*cabinet.dll"="native,builtin"\n', 'Global Cabinet'),
        ):
            self.registry.write_text(text)
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                wrapper.verify_installed(self.game)

    def test_unrelated_prefix_hip_copy_blocks_launch_without_being_changed(self):
        previous = self.system / 'AMDHIP64_7.DLL'
        previous.write_bytes(b'other HIP')
        with self.assertRaisesRegex(ValueError, 'Changed activation file'):
            wrapper.verify_installed(self.game)
        self.assertEqual(previous.read_bytes(), b'other HIP')

    def test_new_install_requires_system32_hip_and_old_receipt_remains_readable(self):
        (self.system / runtime.HIP_DLL).unlink()
        with self.assertRaises((ValueError, OSError)):
            wrapper.verify_installed(self.game)
        receipt = self.installed / runtime.RECEIPT
        record = json.loads(receipt.read_text())
        record["schema"] = 1
        receipt.write_text(json.dumps(record))
        wrapper.verify_installed(self.game)

    def test_bad_inventory_value_cannot_skip_hash_verification(self):
        receipt = self.installed / runtime.RECEIPT
        record = json.loads(receipt.read_text())
        record['files'][runtime.HIP] = None
        receipt.write_text(json.dumps(record))
        with self.assertRaisesRegex(ValueError, 'Invalid NeuralHub activation inventory'):
            wrapper.verify_installed(self.game)


if __name__ == '__main__':
    unittest.main()
