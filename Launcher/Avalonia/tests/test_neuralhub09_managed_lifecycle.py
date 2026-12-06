"""Exercise durable recovery on disk without starting a game or Proton."""
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import neuralhub09_managed_lifecycle as managed


class CabinetExportsTests(unittest.TestCase):
    def test_selected_cabinet_ordinals_and_extra_exports_are_preserved(self):
        import struct
        from tools.neuralhub_lzms import build_cabinet_proxy as proxy
        data = bytearray(4096)
        def put(off, fmt, *values):
            struct.pack_into("<"+fmt, data, off, *values)
        data[:2] = b"MZ"
        put(60, "I", 128)
        data[128:132] = bytes((80, 69, 0, 0))
        put(132, "HH", 0x8664, 1)
        put(148, "H", 240)
        opt = 152
        put(opt, "H", 0x20b)
        put(opt+112, "II", 0x1000, 0x300)
        put(opt+240+8, "IIII", 2048, 0x1000, 2048, 512)
        # One sparse table beginning at ordinal 38, including a collision at
        # the historical preferred ordinal 40 and an existing Decompress.
        names = {38: "FCICreate", 39: "FDICreate", 40: "FDICopy",
                 42: "ExtraExport", 44: "Decompress"}
        put(512+16, "IIIIII", 38, 7, len(names), 0x1040, 0x1080, 0x10c0)
        for i, (ordinal, name) in enumerate(names.items()):
            put(512+0x40+(ordinal-38)*4, "I", 0x1400)
            put(512+0x80+i*4, "I", 0x1100+i*32)
            put(512+0xc0+i*2, "H", ordinal-38)
            raw = name.encode()+bytes((0,))
            pos = 512+0x100+i*32
            data[pos:pos+len(raw)] = raw
        self.assertEqual(proxy.export_table(bytes(data)), names)
        lines = proxy.forwarding_lines(names)
        self.assertIn("    ExtraExport=cabinet_original.ExtraExport @42", lines)
        self.assertIn("    Decompress=amdnr_lzms.Decompress @44", lines)
        self.assertIn("    CreateDecompressor=amdnr_lzms.CreateDecompressor @41", lines)
        self.assertIn("    CloseDecompressor=amdnr_lzms.CloseDecompressor @45", lines)
        self.assertIn("    FDICopy=cabinet_original.FDICopy @40", lines)


class FakeRegistry:
    def __init__(self, pfx):
        self.key = managed.registry.key_for("fixture.exe")
        self.prefix = pfx
        self.values = {"unrelated": "builtin"}
        self.probes = 0

    def get(self, name):
        self.probes += 1
        return self.values.get(name)

    def set(self, name, value):
        self.values[name] = value

    def delete(self, name):
        self.values.pop(name, None)


class ManagedLifecycleTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.game = self.base / "game"
        self.game.mkdir()
        (self.game / "fixture.exe").write_bytes(b"game")
        self.pfx = self.base / "prefix"
        self.system = self.pfx / "drive_c/windows/system32"
        self.system.mkdir(parents=True)
        self.original = self.pfx / "reviewed.dll"
        self.original.write_bytes(b"reviewed original")
        self.cabinet = self.system / "cabinet.dll"
        self.cabinet.symlink_to("../../../reviewed.dll")
        original_sha = managed.files.digest(self.original)
        patcher = patch.object(managed.prefix.proxy, "ORIGINAL_SHA", original_sha)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.original_state = managed.prefix.state(self.cabinet)
        self.reg = FakeRegistry(self.pfx)
        self.payload = self.base / "payload"
        self.payload.mkdir()
        self.config = managed.check.PRIVATE + "/settings.ini"
        self.assets = {
            "OptiScaler.ini": b"root configuration",
            "version.dll": b"proxy",
            "amdnr-linux/run.sh": b"wrapper",
            self.config: b"host configuration",
            "resource/shared.bin": b"shared resource",
        }
        self.hashes = {}
        for name, data in self.assets.items():
            target = self.payload / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            self.hashes[name] = managed.files.digest(target)
        borrowed = self.game / "resource/shared.bin"
        borrowed.parent.mkdir()
        borrowed.write_bytes(self.assets["resource/shared.bin"])
        self.sources = {}
        for name in managed.prefix.NAMES:
            path = self.base / name
            path.write_bytes(self.original.read_bytes() if name == "cabinet_original.dll" else name.encode())
            self.sources[name] = path

    def tx(self):
        return managed.Lifecycle(self.game, self.reg, self.payload, self.hashes,
                                 self.sources, "version %command%", metadata={"appid": "1"})

    def recover(self):
        return managed.Lifecycle(self.game, self.reg)

    def assert_recovery(self, tx):
        self.assertEqual(self.reg.values, {"unrelated": "builtin"})
        self.assertEqual(managed.prefix.state(self.cabinet), self.original_state)
        self.assertFalse(any((self.system / n).exists() for n in managed.prefix.NAMES[1:]))
        self.assertFalse(tx.preview.exists())
        self.assertFalse(tx.registry_journal.exists())
        self.assertFalse(tx.prefix_journal.exists())
        self.assertFalse(tx.game_journal.exists())
        self.assertFalse((self.game / managed.check.PRIVATE).exists())
        self.assertFalse((self.game / "amdnr-linux").exists())
        self.assertEqual((self.game / "resource/shared.bin").read_bytes(), self.assets["resource/shared.bin"])

    def prepare_borrowed_cabinet(self):
        self.cabinet.unlink()
        for name, source in self.sources.items():
            (self.system / name).write_bytes(source.read_bytes())
        return {name: managed.prefix.state(self.system / name) for name in managed.prefix.NAMES}

    def test_live_install_recovers_and_retires_orphaned_prefix(self):
        tx = self.tx()
        old = managed.prefix.stage(self.system, tx.prefix_journal, self.sources,
                                   lambda: None, transaction="a" * 32)
        with self.assertRaisesRegex(ValueError, "Existing prefix transaction"):
            tx.preflight()
        installed = tx.install(replace_orphan=True)
        retired = installed["metadata"]["retired_prefix"]
        self.assertTrue(retired["original_restored"])
        saved = Path(retired["journal"])
        self.assertEqual(managed.files.read_json(saved/"receipt.json")["transaction"], old["transaction"])
        self.assertEqual(managed.files.read_json(saved/"receipt.json")["phase"], "restored")
        self.assertNotEqual(installed["transaction"], old["transaction"])
        self.recover().restore()
        self.assert_recovery(tx)
        self.assertTrue(saved.exists())

    def test_live_install_retires_unrecoverable_prefix_without_losing_backups(self):
        tx = self.tx()
        managed.prefix.stage(self.system, tx.prefix_journal, self.sources,
                             lambda: None, transaction="b" * 32)
        alias = self.system / "amdnr_lzms.dll"
        alias.unlink()
        alias.write_bytes(b"externally replaced compatibility file")
        before = {name: managed.prefix.state(self.system/name) for name in managed.prefix.NAMES}
        installed = tx.install(replace_orphan=True)
        retired = installed["metadata"]["retired_prefix"]
        self.assertFalse(retired["original_restored"])
        saved = Path(retired["journal"])
        self.assertTrue((saved/"originals/cabinet.dll").is_symlink())
        self.assertEqual(alias.read_bytes(), self.sources["amdnr_lzms.dll"].read_bytes())
        self.recover().restore()
        self.assertEqual(before, {name: managed.prefix.state(self.system/name) for name in before})
        self.assertTrue(saved.is_dir())

    def test_live_install_never_retires_active_game_transaction(self):
        tx = self.tx()
        first = tx.install()
        with self.assertRaisesRegex(ValueError, "Existing managed lifecycle"):
            tx.install(replace_orphan=True)
        self.assertEqual(managed.files.read_json(tx.prefix_journal/"receipt.json")["transaction"],
                         first["transaction"])
        self.recover().restore()
        self.assert_recovery(tx)

    def test_system32_hip_is_managed_and_restored_with_cabinet(self):
        source = self.base / "compiled-hip.dll"
        source.write_bytes(b"locally compiled HIP7 PE")
        self.sources[managed.prefix.HIP] = source
        target = self.system / managed.prefix.HIP
        for existing in (None, b"prior HIP DLL"):
            with self.subTest(existing=existing):
                if existing is not None:
                    target.write_bytes(existing)
                tx = self.tx()
                record = tx.install()
                self.assertEqual(target.read_bytes(), source.read_bytes())
                self.assertEqual(record["cabinet_hashes"][managed.prefix.HIP],
                                 managed.files.digest(source))
                self.assertTrue(tx.status(verify=True)["integrity"]["ok"])
                self.recover().restore()
                if existing is None:
                    self.assertFalse(target.exists())
                else:
                    self.assertEqual(target.read_bytes(), existing)
                    target.unlink()
                self.assert_recovery(tx)

    def test_interrupted_prefix_with_hip_restores_previous_state(self):
        source = self.base / "compiled-hip.dll"
        source.write_bytes(b"locally compiled HIP7 PE")
        self.sources[managed.prefix.HIP] = source
        tx = self.tx()
        tx.install(stop="prefix")
        self.assertTrue((self.system / managed.prefix.HIP).exists())
        self.recover().restore()
        self.assertFalse((self.system / managed.prefix.HIP).exists())
        self.assert_recovery(tx)

    def test_identical_cabinet_is_borrowed_without_prefix_file_writes(self):
        before = self.prepare_borrowed_cabinet()
        tx = self.tx()
        self.assertIsNone(tx.preflight())
        tx.install()
        journal = managed.files.read_json(tx.prefix_journal / "receipt.json")
        self.assertEqual(journal["mode"], "borrowed")
        self.assertEqual(journal["before"], journal["after"])
        self.assertEqual(set(tx.prefix_journal.iterdir()), {tx.prefix_journal / "receipt.json"})
        self.assertTrue(tx.status(verify=True)["integrity"]["ok"])
        self.assertEqual(before, {name: managed.prefix.state(self.system / name) for name in before})
        self.recover().restore()
        self.assertEqual(before, {name: managed.prefix.state(self.system / name) for name in before})
        self.assertEqual(self.reg.values, {"unrelated": "builtin"})
        self.assertFalse(tx.prefix_journal.exists())

    def test_nonidentical_cabinet_and_aliases_are_replaced_and_restored(self):
        self.prepare_borrowed_cabinet()
        self.cabinet.write_bytes(b"older patched Cabinet")
        alias = self.system / "amdnr_lzms.dll"
        alias.unlink()
        alias.symlink_to(self.sources["amdnr_lzms.dll"])
        before = {name: managed.prefix.state(self.system / name) for name in managed.prefix.NAMES}
        tx = self.tx()
        self.assertIsNone(tx.preflight())
        tx.install()
        for name, source in self.sources.items():
            self.assertEqual((self.system / name).read_bytes(), source.read_bytes())
            self.assertFalse((self.system / name).is_symlink())
        self.recover().restore()
        self.assertEqual(before, {name: managed.prefix.state(self.system / name) for name in before})
        self.assertTrue(alias.is_symlink())

    def test_missing_cabinet_is_installed_and_removed(self):
        self.cabinet.unlink()
        tx = self.tx()
        tx.install()
        self.assertTrue(self.cabinet.is_file())
        self.recover().restore()
        self.assertFalse(self.cabinet.exists())

    def test_changed_borrowed_cabinet_is_reported_but_not_removed(self):
        self.prepare_borrowed_cabinet()
        tx = self.tx()
        tx.install()
        self.cabinet.write_bytes(b"unrelated external change")
        integrity = self.recover().status(verify=True)["integrity"]
        self.assertFalse(integrity["ok"])
        self.assertTrue(any("Cabinet" in issue for issue in integrity["problems"]))
        self.recover().restore()
        self.assertEqual(self.cabinet.read_bytes(), b"unrelated external change")
        self.assertEqual(self.reg.values, {"unrelated": "builtin"})

    def test_receipt_and_integrity_use_final_paths(self):
        tx = self.tx()
        self.assertIsNone(tx.preflight())
        self.assertEqual(self.reg.probes, 0)
        self.assertFalse(tx.control.exists())
        installed = tx.install()
        self.assertEqual(installed["phase"], "staged")
        self.assertEqual(managed.read_receipt(tx.receipt)["metadata"], {"appid": "1"})
        count = self.reg.probes
        self.assertFalse(self.recover().status()["integrity"]["checked"])
        self.assertEqual(self.reg.probes, count)
        self.assertTrue(self.recover().status(verify=True)["integrity"]["ok"])
        self.assertNotEqual(managed.game.identity(self.game / "version.dll"),
                            managed.game.identity(self.payload / "version.dll"))
        binding = dict(installed)
        binding["game"] = str(self.base / "copied")
        managed.files.atomic_json(tx.receipt, binding)
        with self.assertRaisesRegex(ValueError, "identity changed"):
            self.recover().restore()
        self.assertTrue((self.game / "version.dll").exists())

    def test_launcher_adapter_persists_structured_options_and_recovers(self):
        import neuralhub_game

        exe = self.game / "fixture.exe"
        ctx = SimpleNamespace(executable=exe, guard=lambda: None)
        tx = neuralhub_game.GameLifecycle(ctx, self.reg, self.payload, self.hashes, self.sources,
                                          {"manager": "avalonia-neuralhub", "executable": str(exe)})
        tx.install()
        receipt = neuralhub_game.state(exe)
        self.assertEqual(receipt["options"], {"wrapper": str(self.game / "amdnr-linux/run.sh")})
        self.assertTrue(neuralhub_game.active(exe))
        neuralhub_game.GameLifecycle(ctx, self.reg).restore()
        self.assertFalse(neuralhub_game.active(exe))
        self.assert_recovery(tx)

    def test_in_place_config_edits_are_preserved_and_reinstallable_without_cache(self):
        tx = self.tx()
        first = tx.install()
        config = self.game / self.config
        config.write_bytes(b"my edits")
        (self.game / "OptiScaler.ini").write_bytes(b"")
        self.assertEqual((self.payload / self.config).read_bytes(), self.assets[self.config])
        self.assertFalse(tx.status(verify=True)["integrity"]["ok"])
        new_payload = self.base / "cache-moved"
        self.payload.rename(new_payload)
        for path in self.sources.values():
            path.rename(path.with_suffix(".offline"))
        recovered = self.recover().restore()
        self.assert_recovery(tx)
        self.assertEqual(recovered, self.recover().restore())
        backups = recovered["preserved_configs"]
        self.assertEqual(Path(backups[self.config]).read_bytes(), b"my edits")
        self.assertEqual(Path(backups["OptiScaler.ini"]).read_bytes(), b"")
        self.assertTrue(Path(backups[self.config]).is_relative_to(tx.control / "recovery" / first["transaction"]))
        new_payload.rename(self.payload)
        for path in self.sources.values():
            path.with_suffix(".offline").rename(path)
        self.assertEqual(self.tx().preflight()["phase"], "restored")
        self.assertNotEqual(self.tx().install()["transaction"], first["transaction"])
        self.assertEqual(config.read_bytes(), self.assets[self.config])
        self.assertEqual(Path(backups[self.config]).read_bytes(), b"my edits")
        self.recover().restore()
        self.assert_recovery(tx)

    def test_opt_in_preserves_atomically_replaced_configs_with_independent_copies(self):
        tx = self.tx()
        tx.install()
        targets = {"OptiScaler.ini": b"launcher settings", self.config: b"private preferences"}
        replacement_ids = {}
        for name, changes in targets.items():
            target = self.game / name
            editor_output = target.with_suffix(".tmp")
            editor_output.write_bytes(changes)
            editor_output.replace(target)
            replacement_ids[name] = managed.game.identity(target)
        with self.assertRaisesRegex(ValueError, "externally replaced"):
            self.recover().restore()
        self.assertEqual(self.reg.get(managed.registry.VALUE), managed.registry.DESIRED)
        for name, changes in targets.items():
            self.assertEqual((self.game / name).read_bytes(), changes)
        recovered = self.recover().restore(preserve_replaced_configs=True)
        self.assert_recovery(tx)
        for name, changes in targets.items():
            saved = Path(recovered["preserved_configs"][name])
            self.assertEqual(saved.read_bytes(), changes)
            self.assertNotEqual(managed.game.identity(saved), replacement_ids[name])

    def test_config_approval_cannot_remove_other_externally_replaced_ini(self):
        name = managed.check.PRIVATE + "/data/index.ini"
        index = self.payload / name
        index.parent.mkdir()
        index.write_bytes(b"reviewed model index")
        self.hashes[name] = managed.files.digest(index)
        self.tx().install()
        target = self.game / name
        target.unlink()
        target.write_bytes(b"external model index")
        with self.assertRaisesRegex(ValueError, "externally replaced"):
            self.recover().restore(preserve_replaced_configs=True)
        self.assertEqual(target.read_bytes(), b"external model index")
        self.assertEqual(self.reg.get(managed.registry.VALUE), managed.registry.DESIRED)

    def test_recover_replaced_config_after_interruption_following_unlink(self):
        tx = self.tx()
        tx.install()
        target = self.game / self.config
        target.unlink()
        target.write_bytes(b"preserve after crash")
        unlink = Path.unlink
        def fail_after_unlink(path, **kwargs):
            unlink(path, **kwargs)
            if path == target:
                raise RuntimeError("crash after config unlink")
        with patch.object(Path, "unlink", new=fail_after_unlink):
            with self.assertRaisesRegex(RuntimeError, "crash after config unlink"):
                self.recover().restore(preserve_replaced_configs=True)
        self.assertFalse(target.exists())
        restored = self.recover().restore(preserve_replaced_configs=True)
        self.assertEqual(Path(restored["preserved_configs"][self.config]).read_bytes(), b"preserve after crash")
        self.assert_recovery(tx)

    def test_reinstall_keeps_unrelated_wrapper_log_but_rejects_legacy_marker(self):
        tx = self.tx()
        first = tx.install()
        log = self.game / "amdnr-linux/launch.log"
        log.write_bytes(b"launch diagnostics")
        self.recover().restore()
        self.assertEqual(list(log.parent.iterdir()), [log])
        marker = log.parent / "COMPONENTS.json"
        marker.write_bytes(b"legacy ownership")
        with self.assertRaisesRegex(ValueError, "requires separate adoption"):
            self.tx().preflight()
        marker.unlink()
        self.assertEqual(self.tx().preflight()["phase"], "restored")
        self.assertNotEqual(self.tx().install()["transaction"], first["transaction"])
        self.assertEqual(log.read_bytes(), b"launch diagnostics")
        self.recover().restore()
        self.assertEqual(list(log.parent.iterdir()), [log])

    def test_force_quarantine_detaches_game_when_prefix_is_unavailable(self):
        from bridge_force_remove import quarantine_neuralhub
        tx = self.tx()
        record = tx.install()
        binary = self.game / "VERSION.DLL"
        (self.game / "version.dll").rename(binary)
        binary.write_bytes(b"modified loader")
        unrelated = self.game / "save.dat"
        unrelated.write_bytes(b"save")
        result = quarantine_neuralhub(self.game / "fixture.exe", record, "prefix unavailable")
        self.assertEqual(result["issues"], [])
        snapshot = Path(result["forced_quarantine"])
        self.assertEqual((snapshot / "original/VERSION.DLL").read_bytes(), b"modified loader")
        self.assertFalse(binary.exists())
        self.assertFalse(tx.control.exists())
        self.assertFalse(tx.game_journal.exists())
        self.assertTrue(tx.prefix_journal.exists())
        self.assertEqual(unrelated.read_bytes(), b"save")
        self.assertEqual((self.game / "resource/shared.bin").read_bytes(), self.assets["resource/shared.bin"])

    def test_force_removes_replaced_binary_but_preserves_borrowed_and_unrelated_files(self):
        tx = self.tx()
        tx.install()
        binary = self.game / "version.dll"
        binary.unlink()
        binary.write_bytes(b"changed proxy")
        wrapper = self.game / "amdnr-linux/run.sh"
        wrapper.write_bytes(b"changed wrapper")
        unrelated = self.game / "save.dat"
        unrelated.write_bytes(b"save")
        result = self.recover().restore(force_owned=True)
        for name, value in (("version.dll", b"changed proxy"), ("amdnr-linux/run.sh", b"changed wrapper")):
            self.assertFalse((self.game / name).exists())
            self.assertEqual(Path(result["preserved_configs"][name]).read_bytes(), value)
        self.assertEqual(unrelated.read_bytes(), b"save")
        self.assert_recovery(tx)


    def test_force_restore_preserves_externally_replaced_owned_shader(self):
        name = "dlssnr-amd/aco/shaders/accumulation.txt"
        source = self.payload / name
        source.parent.mkdir(parents=True)
        source.write_bytes(b"staged shader")
        self.assets[name] = b"staged shader"
        self.hashes[name] = managed.files.digest(source)

        tx = self.tx()
        tx.install()
        target = self.game / name
        target.unlink()
        target.write_bytes(b"external edit")

        result = self.recover().restore(force_owned=True)

        self.assertFalse(target.exists())
        saved = Path(result["preserved_configs"][name])
        self.assertEqual(saved.read_bytes(), b"external edit")
        self.assertEqual(source.read_bytes(), b"staged shader")
        self.assert_recovery(tx)


    def test_approved_repair_preserves_changed_proxy(self):
        for replace_inode in (False, True):
            with self.subTest(replace_inode=replace_inode):
                tx = self.tx()
                tx.install()
                target = self.game / "version.dll"
                if replace_inode:
                    target.unlink()
                target.write_bytes(b"replacement loader")
                restored = self.recover().restore(preserve_replaced_configs=True)
                self.assertEqual(Path(restored["preserved_configs"]["version.dll"]).read_bytes(),
                                 b"replacement loader")
                self.assertFalse(target.exists())
                self.assert_recovery(tx)

    def test_identical_external_game_replacement_does_not_change_prefix(self):
        self.tx().install()
        target = self.game / "version.dll"
        target.unlink()
        target.write_bytes(self.assets["version.dll"])
        with self.assertRaisesRegex(ValueError, "externally replaced"):
            self.recover().restore()
        self.assertEqual(target.read_bytes(), self.assets["version.dll"])
        self.assertEqual(self.reg.get(managed.registry.VALUE), managed.registry.DESIRED)
        self.assertTrue((self.system / "cabinet_original.dll").exists())
        target.unlink()
        self.recover().restore()
        self.assert_recovery(self.tx())

    def test_case_renamed_proxy_is_a_recovery_conflict(self):
        tx = self.tx()
        tx.install()
        renamed = self.game / "VERSION.DLL"
        (self.game / "version.dll").rename(renamed)
        with self.assertRaisesRegex(ValueError, "Case-insensitive game target conflict"):
            self.recover().restore()
        self.assertEqual(renamed.read_bytes(), self.assets["version.dll"])
        self.assertEqual(self.reg.get(managed.registry.VALUE), managed.registry.DESIRED)
        renamed.rename(self.game / "version.dll")
        self.recover().restore()
        self.assert_recovery(tx)

    def test_recover_before_local_receipt_is_published(self):
        tx = self.tx()
        atomic_json = managed.game.atomic_json
        def fail_before_local_receipt(path, record):
            if path == tx.game_journal / "receipt.json":
                raise RuntimeError("crash before game receipt")
            atomic_json(path, record)
        with patch.object(managed.game, "atomic_json", side_effect=fail_before_local_receipt):
            with self.assertRaisesRegex(RuntimeError, "crash before game receipt"):
                tx.install()
        self.assertEqual(tx.status()["phase"], "prepared")
        self.assertTrue(tx.game_journal.is_dir())
        self.assertFalse((self.game / "version.dll").exists())
        self.recover().restore()
        self.assert_recovery(tx)

    def test_modified_binary_is_not_deleted(self):
        tx = self.tx()
        tx.install()
        target = self.game / "version.dll"
        target.write_bytes(b"different binary")
        with self.assertRaisesRegex(ValueError, "Modified managed game file"):
            self.recover().restore()
        self.assertEqual(target.read_bytes(), b"different binary")
        self.assertEqual(self.reg.get(managed.registry.VALUE), managed.registry.DESIRED)
        target.write_bytes(self.assets["version.dll"])
        self.recover().restore()
        self.assert_recovery(tx)

    def test_recover_at_each_public_stage_checkpoint(self):
        for stop in ("game", "prefix", "registry"):
            with self.subTest(stop=stop):
                tx = self.tx()
                tx.install(stop)
                self.assertEqual(self.recover().restore()["phase"], "restored")
                self.assert_recovery(tx)

    def test_recover_after_game_link_before_checkpoint(self):
        tx = self.tx()
        link = managed.game.os.link
        def fail_after_link(src, dst, **kwargs):
            link(src, dst, **kwargs)
            if dst == self.game / "OptiScaler.ini":
                raise RuntimeError("crash after link")
        with patch.object(managed.game.os, "link", side_effect=fail_after_link):
            with self.assertRaisesRegex(RuntimeError, "crash after link"):
                tx.install()
        self.assertEqual(tx.status()["phase"], "game_prepared")
        self.recover().restore()
        self.assertFalse((self.game / "OptiScaler.ini").exists())
        self.assert_recovery(tx)

    def test_recover_after_prefix_proxy_replace_before_checkpoint(self):
        tx = self.tx()
        replace = managed.prefix.os.replace
        def fail_after_replace(src, dst, **kwargs):
            replace(src, dst, **kwargs)
            if dst == self.cabinet:
                raise RuntimeError("crash after Cabinet replace")
        with patch.object(managed.prefix.os, "replace", side_effect=fail_after_replace):
            with self.assertRaisesRegex(RuntimeError, "crash after Cabinet replace"):
                tx.install()
        self.assertEqual(tx.status()["phase"], "prefix_prepared")
        self.recover().restore()
        self.assert_recovery(tx)

    def test_recover_after_registry_write_before_checkpoint(self):
        tx = self.tx()
        setter = self.reg.set
        def fail_after_set(*args):
            setter(*args)
            raise RuntimeError("crash after registry write")
        with patch.object(self.reg, "set", side_effect=fail_after_set):
            with self.assertRaisesRegex(RuntimeError, "crash after registry write"):
                tx.install()
        self.assertEqual(tx.status()["phase"], "registry_prepared")
        self.assertEqual(self.reg.get(managed.registry.VALUE), managed.registry.DESIRED)
        self.recover().restore()
        self.assert_recovery(tx)

    def test_recover_interruption_between_backup_link_and_live_unlink(self):
        tx = self.tx()
        installed = tx.install()
        target = self.game / self.config
        target.write_bytes(b"do not lose")
        expected = tx.control / "recovery" / installed["transaction"] / self.config
        link = managed.game.os.link
        def fail_after_backup(src, dst, **kwargs):
            link(src, dst, **kwargs)
            if dst == expected:
                raise RuntimeError("crash after backup")
        with patch.object(managed.game.os, "link", side_effect=fail_after_backup):
            with self.assertRaisesRegex(RuntimeError, "crash after backup"):
                self.recover().restore()
        self.assertTrue(target.is_file())
        self.assertEqual(expected.read_bytes(), b"do not lose")
        self.assertEqual(self.recover().restore()["preserved_configs"][self.config], str(expected))
        self.assert_recovery(tx)

    def test_recover_partial_cleanup(self):
        tx = self.tx()
        tx.install()
        remove = shutil.rmtree
        def remove_then_crash(path):
            remove(path)
            raise RuntimeError("crash after deleting journal")
        with patch.object(managed.shutil, "rmtree", side_effect=remove_then_crash):
            with self.assertRaisesRegex(RuntimeError, "crash after deleting journal"):
                self.recover().restore()
        self.assertEqual(self.recover().status()["phase"], "cleaning")
        self.recover().restore()
        self.assert_recovery(tx)

    def test_missing_component_receipt_does_not_silently_complete(self):
        tx = self.tx()
        tx.install()
        (tx.game_journal / "receipt.json").unlink()
        with self.assertRaisesRegex(ValueError, "Required transaction receipt"):
            self.recover().restore()
        self.assertEqual(self.reg.get(managed.registry.VALUE), managed.registry.DESIRED)


if __name__ == "__main__":
    unittest.main()
