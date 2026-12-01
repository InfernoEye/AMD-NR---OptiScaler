"""Read-only inventory of community manager and legacy launcher records."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from amdnr_launcher import installation_report


class CommunityInstallationReportTests(unittest.TestCase):
    def test_upstream_version_one_journal_reports_community_not_invalid(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            exe = folder / "Game.exe"
            exe.write_bytes(b"MZ")
            target = folder / "winmm.dll"
            target.write_bytes(b"shared")
            digest = hashlib.sha256(target.read_bytes()).hexdigest()
            backup = folder / ".amdnr-linux-backup"
            backup.mkdir()
            (backup / "winmm.dll").write_bytes(b"original")
            (folder / ".amdnr-linux-install.json").write_text(json.dumps({
                "version": 1, "files": [
                    {"path": "winmm.dll", "sha256": digest, "existed": True}],
                "installed": ["winmm.dll"],
                "launcher": {"proxy_name": "winmm.dll"},
            }))
            with patch("community_bridge.status", return_value={
                "installed_runtime": "0.6.0",
                "installed_host_version": "0.3.5.8.28",
                "migration_pending": False, "rollback_prepared": True,
            }):
                result = installation_report(exe)
            self.assertEqual(result["status"], "community_managed")
            self.assertEqual(result["record_kind"], "community_bridge")
            self.assertEqual(result["installed_runtime"], "0.6.0")
            self.assertEqual(result["installed_host_version"], "0.3.5.8.28")
            self.assertEqual(result["verified"], 1)
            self.assertEqual(result["backups_missing"], 0)
            self.assertEqual(result["modified_paths"], [])
            self.assertEqual(result["missing_paths"], [])
            self.assertEqual(result["backup_missing_paths"], [])

    def test_modified_entry_requires_attention_and_does_not_change_file(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            exe = folder / "Game.exe"
            exe.write_bytes(b"MZ")
            target = folder / "winmm.dll"
            target.write_bytes(b"edited")
            (folder / ".amdnr-linux-install.json").write_text(json.dumps({
                "version": 1, "files": [
                    {"path": "winmm.dll", "sha256": "0" * 64, "existed": False}],
                "installed": ["winmm.dll"], "launcher": {},
            }))
            with patch("community_bridge.status", return_value={}):
                result = installation_report(exe)
            self.assertEqual(result["status"], "needs_attention")
            self.assertEqual(result["modified"], 1)
            self.assertEqual(result["modified_paths"], ["winmm.dll"])
            self.assertEqual(result["missing_paths"], [])
            self.assertEqual(target.read_bytes(), b"edited")

    def test_invalid_community_journal_is_never_claimed_healthy(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            exe = folder / "Game.exe"
            exe.write_bytes(b"MZ")
            (folder / ".amdnr-linux-install.json").write_text(json.dumps({
                "version": 1, "files": [{"path": "../bad", "sha256": "0" * 64,
                                        "existed": False}],
                "installed": ["../bad"], "launcher": {},
            }))
            with patch("community_bridge.status") as status:
                result = installation_report(exe)
            self.assertEqual(result["status"], "invalid_record")
            status.assert_not_called()

    def test_legacy_record_still_works(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            exe = folder / "Game.exe"
            exe.write_bytes(b"MZ")
            target = folder / "winmm.dll"
            target.write_bytes(b"legacy")
            (folder / ".amdnr-linux-install.json").write_text(json.dumps({
                "format": 1, "files": [
                    {"path": "winmm.dll",
                     "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
                     "backed_up": False}],
                "alias": "winmm.dll",
            }))
            result = installation_report(exe)
            self.assertEqual(result["status"], "healthy")
            self.assertEqual(result["verified"], 1)


if __name__ == "__main__":
    unittest.main()
