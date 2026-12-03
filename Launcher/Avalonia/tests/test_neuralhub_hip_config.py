"""Regression tests for managed NeuralHub global HIP backend setting."""
import json
from pathlib import Path
import tempfile
import unittest
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import neuralhub_hip_config as config


class NeuralHubHipSettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.vendor = self.root / "pfx/drive_c/users/user/AppData/Local/Danielblnc/NeuralHub"
        self.vendor.mkdir(parents=True)
        self.target = self.vendor / "settings.ini"
        self.journal = self.root / "private-cache" / "neuralhub-hip-config"

    def test_locates_global_settings_in_one_proton_user_profile(self):
        # Steam prefixes also contain Public/Default profiles; only the real
        # user's existing NeuralHub LocalAppData is eligible.
        public = self.root / "pfx/drive_c/users/Public"
        public.mkdir()
        discovered = config.settings_for_prefix(self.root / "pfx")
        self.assertEqual(discovered, self.target)

    def test_refuses_ambiguous_neuralhub_profiles(self):
        second = self.root / "pfx/drive_c/users/other/AppData/Local/Danielblnc/NeuralHub"
        second.mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "unambiguously"):
            config.settings_for_prefix(self.root / "pfx")

    def test_refuses_symlinked_neuralhub_profile(self):
        other = self.root / "pfx/drive_c/users/other"
        other.symlink_to(self.vendor.parents[3], target_is_directory=True)
        self.assertEqual(config.settings_for_prefix(self.root / "pfx"), self.target)

    def test_rejects_symlinked_drive_c_ancestor(self):
        prefix = self.root / "redirected-pfx"
        prefix.mkdir()
        (prefix / "drive_c").symlink_to(self.root / "pfx/drive_c", target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "safe drive_c"):
            config.settings_for_prefix(prefix)

    def test_rejects_symlinked_appdata_ancestor(self):
        other = self.root / "other-pfx/drive_c/users/user"
        other.mkdir(parents=True)
        (other / "AppData").symlink_to(
            self.root / "pfx/drive_c/users/user/AppData", target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "unambiguously"):
            config.settings_for_prefix(self.root / "other-pfx")
        self.assertTrue(self.vendor.exists())

    def test_inserts_into_correct_section_preserving_other_settings_and_crlf(self):
        original = b"[Display]\r\nScale=80\r\n[Compute]\r\nBackend=Auto ; user note\r\n[Logging]\r\nLevel=1\r\n"
        result = config.render_hip_setting(original)
        self.assertIn(b"Backend=HIP ; user note\r\n", result)
        self.assertIn(b"Scale=80\r\n", result)
        self.assertIn(b"Level=1\r\n", result)
        self.assertEqual(config.render_hip_setting(result), result)

    def test_appends_section_if_missing(self):
        original = b"[Display]\nScale=80"
        result = config.render_hip_setting(original)
        self.assertTrue(result.endswith(b"[Compute]\nBackend=HIP\n"))
        self.assertEqual(config.render_hip_setting(result), result)

    def test_rejects_duplicate_compute_sections_and_backend_keys(self):
        for original in (b"[Compute]\nBackend=Auto\n[Compute]\nBackend=HIP\n",
                         b"[Compute]\nBackend=Auto\nBackend=HIP\n"):
            with self.subTest(original=original):
                with self.assertRaisesRegex(ValueError, "Duplicate"):
                    config.render_hip_setting(original)

    def test_transactional_apply_and_restore(self):
        original = b"[Compute]\nBackend=Auto\n[Other]\nKeep=1\n"
        self.target.write_bytes(original)
        with self.assertRaisesRegex(ValueError, "approval"):
            config.apply(self.target, self.journal)
        self.assertEqual(self.target.read_bytes(), original)
        result = config.apply(self.target, self.journal, approved=True)
        self.assertTrue(result["changed"])
        self.assertEqual(self.journal.joinpath(config.ORIGINAL).read_bytes(), original)
        record = json.loads(self.journal.joinpath(config.RECEIPT).read_text())
        self.assertEqual(record["old_sha256"], config._sha(original))
        self.assertEqual(record["new_sha256"], config._sha(self.target.read_bytes()))
        self.assertIn(b"Backend=HIP", self.target.read_bytes())
        back = config.restore(self.target, self.journal)
        self.assertTrue(back["restored"])
        self.assertEqual(self.target.read_bytes(), original)
        self.assertTrue(self.journal.is_dir())

    def test_restore_refuses_postinstall_user_modification(self):
        self.target.write_bytes(b"[Compute]\nBackend=Auto\n")
        config.apply(self.target, self.journal, approved=True)
        changed = b"[Compute]\nBackend=HIP\n[Manual]\nCustom=Yes\n"
        self.target.write_bytes(changed)
        with self.assertRaisesRegex(ValueError, "modified"):
            config.restore(self.target, self.journal)
        self.assertEqual(self.target.read_bytes(), changed)

    def test_missing_original_is_removed_on_rollback(self):
        config.apply(self.target, self.journal, approved=True)
        self.assertTrue(self.target.exists())
        config.restore(self.target, self.journal)
        self.assertFalse(self.target.exists())

    def test_existing_journal_not_overwritten(self):
        self.target.write_bytes(b"[Compute]\nBackend=Auto\n")
        config.apply(self.target, self.journal, approved=True)
        receipt = self.journal / config.RECEIPT
        original = self.journal / config.ORIGINAL
        saved = (receipt.read_bytes(), original.read_bytes(), self.target.read_bytes())
        repeat = config.apply(self.target, self.journal, approved=True)
        self.assertFalse(repeat["changed"])
        self.assertTrue(repeat["already_configured"])
        self.assertTrue(repeat["recovery_required"])
        self.assertEqual(saved, (receipt.read_bytes(), original.read_bytes(), self.target.read_bytes()))
        self.target.write_bytes(b"[Compute]\nBackend=Auto\n")
        with self.assertRaisesRegex(ValueError, "recovery journal"):
            config.apply(self.target, self.journal, approved=True)
        self.assertEqual(saved[:2], (receipt.read_bytes(), original.read_bytes()))

    def test_existing_journal_rejects_corrupted_backup(self):
        self.target.write_bytes(b"[Compute]\nBackend=Auto\n")
        config.apply(self.target, self.journal, approved=True)
        (self.journal / config.ORIGINAL).write_bytes(b"corrupted")
        before = self.target.read_bytes()
        with self.assertRaisesRegex(ValueError, "missing or corrupt"):
            config.apply(self.target, self.journal, approved=True)
        self.assertEqual(before, self.target.read_bytes())

    def test_wrong_game_local_ini_path_rejected(self):
        unrelated = self.root / "Game/NeuralHub/settings.ini"
        unrelated.parent.mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "vendor"):
            config.apply(unrelated, self.journal, approved=True)
        self.assertFalse(unrelated.exists())

    def test_symlink_config_is_refused(self):
        original = self.root / "original.ini"
        original.write_bytes(b"[Compute]\nBackend=Auto\n")
        self.target.symlink_to(original)
        with self.assertRaisesRegex(ValueError, "symlink"):
            config.apply(self.target, self.journal, approved=True)
        self.assertFalse(self.journal.exists())


if __name__ == "__main__":
    unittest.main()
