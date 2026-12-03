import os
from pathlib import Path
import tempfile
import unittest

import neuralhub09_steam_prefix as resolver


class PrefixTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.owner = self.root / "library/steamapps"
        self.steam = self.root / "steam"
        self.proc = self.root / "proc"
        self.proc.mkdir()
        self.exe = self.owner / "common/Game/Binaries/Game.exe"
        self.exe.parent.mkdir(parents=True)
        self.exe.touch()
        (self.owner / "appmanifest_123.acf").write_text(
            '"AppState" { "appid" "123" "installdir" "Game" }')
        self.compat = self.steam / "steamapps/compatdata/123"
        self.pfx = self.make_prefix(self.compat)

    @staticmethod
    def make_prefix(compat):
        pfx = compat / "pfx"
        (pfx / "drive_c/windows/system32").mkdir(parents=True)
        (pfx / "user.reg").touch()
        return pfx

    def resolve(self):
        return resolver.resolve(self.exe, "123", [self.steam], proc=self.proc)

    def test_existing_prefix(self):
        report = self.resolve()
        self.assertEqual(report["prefix"], str(self.pfx))
        self.assertFalse(report["prefix_modified"])
        self.assertFalse(report["deployment_allowed"])

    def test_symlink_deduplicated(self):
        alias = self.owner / "compatdata/123"
        alias.parent.mkdir()
        alias.symlink_to(self.compat, target_is_directory=True)
        report = self.resolve()
        self.assertEqual(len(report["candidates"]), 1)
        self.assertEqual(report["prefix"], str(self.pfx))

    def test_ambiguous_prefix(self):
        self.make_prefix(self.owner / "compatdata/123")
        self.assertEqual(self.resolve()["status"], "blocked")

    def test_live_prefix_priority(self):
        other = self.owner / "compatdata/123"
        self.make_prefix(other)
        process = self.proc / "456"
        process.mkdir()
        (process / "cmdline").write_bytes(b"Z:\\Game\\Game.exe\0")
        (process / "environ").write_bytes(
            b"SteamAppId=123\0STEAM_COMPAT_DATA_PATH=" + os.fsencode(other) + b"\0")
        report = self.resolve()
        self.assertEqual(report["prefix"], str(other / "pfx"))
        self.assertTrue(report["game_running"])
        self.assertFalse(report["deployment_allowed"])

    def test_unidentified_running_game_blocks(self):
        process = self.proc / "456"
        process.mkdir()
        (process / "cmdline").write_bytes(b"Game.exe\0")
        (process / "environ").write_bytes(b"")
        self.assertEqual(self.resolve()["status"], "blocked")

    def test_resolver_argument_not_game(self):
        process = self.proc / "456"
        process.mkdir()
        (process / "cmdline").write_bytes(
            b"python\0neuralhub09_steam_prefix.py\0--game\0" +
            os.fsencode(self.exe) + b"\0")
        (process / "environ").write_bytes(b"")
        report = self.resolve()
        self.assertFalse(report["game_running"])
        self.assertEqual(report["prefix"], str(self.pfx))

    def test_self_pid_ignored(self):
        process = self.proc / str(os.getpid())
        process.mkdir()
        (process / "cmdline").write_bytes(b"Game.exe\0")
        (process / "environ").write_bytes(b"")
        self.assertFalse(self.resolve()["game_running"])

    def test_wine_loader_detected(self):
        process = self.proc / "456"
        process.mkdir()
        (process / "cmdline").write_bytes(b"/usr/bin/wine64\0Game.exe\0")
        (process / "environ").write_bytes(
            b"SteamAppId=123\0STEAM_COMPAT_DATA_PATH=" +
            os.fsencode(self.compat) + b"\0")
        report = self.resolve()
        self.assertTrue(report["game_running"])
        self.assertEqual(report["source"], "running_game_environment")

    def test_wrong_appid(self):
        with self.assertRaises(ValueError):
            resolver.resolve(self.exe, "456", [self.steam], proc=self.proc)


if __name__ == "__main__":
    unittest.main()
