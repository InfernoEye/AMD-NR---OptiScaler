"""Offline tests: synthetic binaries, no game or GPU required."""
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

try:
    from tools import neuralhub09_r30_preflight as preflight
except ImportError:
    import neuralhub09_r30_preflight as preflight


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.game = self.root / "game"
        self.baseline = self.root / "baseline"
        self.game.mkdir()
        self.exe = self.game / "Game.exe"
        self.exe.write_bytes(b"synthetic executable")
        self.r30 = b"synthetic R30"
        self.host = b"synthetic host"
        self.model = b"synthetic model"
        sha = lambda data: hashlib.sha256(data).hexdigest()
        self.model_sha = sha(self.model)
        patches = patch.multiple(preflight, R30=sha(self.r30),
                                 HOST=sha(self.host), MODEL=self.model_sha)
        patches.start()
        self.addCleanup(patches.stop)
        self.private = self.baseline / preflight.PRIVATE
        self.put(self.baseline / "version.dll", self.r30)
        self.put(self.private / "neuralhub_host.dll", self.host)
        self.put(self.private / "settings.ini", b"[Overlay]\nToggleKey=0xE8\n")
        self.put(self.private / "neuralhub.ini", b"[Compatibility]\nGpuSpoof=Off\n")
        for name in ("upscaler", "framegeneration"):
            self.put(self.private / "ffx" / f"amd_fidelityfx_{name}_dx12.dll", b"fixture")
        self.model_path = self.private / "data" / f"nr-{self.model_sha}.dll"
        self.put(self.model_path, self.model)
        self.put(self.private / "data/index.ini",
                 f"[nr]\nFile={self.model_path.name}\nSha256={self.model_sha}\n"
                 "FileVersion=310.9.16.0\nModels=HT, CC\n".encode())

    @staticmethod
    def put(path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def test_clean_preview(self):
        before = list(self.game.iterdir())
        report = preflight.inspect(self.exe, self.baseline)
        self.assertEqual(report["status"], "baseline_preflight_passed")
        self.assertFalse(report["install_ready"])
        self.assertFalse(report["rendering_verified"])
        self.assertEqual(before, list(self.game.iterdir()))

    def test_duplicate_proxy(self):
        self.put(self.game / "version.dll", self.r30)
        self.put(self.game / "DXGI.DLL", self.r30)
        report = preflight.inspect(self.exe, self.baseline)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("Multiple R30 proxy copies", report["blockers"])
        self.assertEqual((self.game / "DXGI.DLL").read_bytes(), self.r30)

    def test_unknown_proxy_preserved(self):
        self.put(self.game / "dxgi.dll", b"unrelated DXGI")
        report = preflight.inspect(self.exe, self.baseline)
        self.assertIn("dxgi.dll", report["blockers"])
        self.assertEqual((self.game / "dxgi.dll").read_bytes(), b"unrelated DXGI")

    def test_wrong_model_bytes(self):
        self.model_path.write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError, "Unexpected SHA256"):
            preflight.inspect(self.exe, self.baseline)

    def test_missing_settings(self):
        (self.private / "settings.ini").unlink()
        with self.assertRaisesRegex(ValueError, "Missing"):
            preflight.inspect(self.exe, self.baseline)

    def test_redirected_host(self):
        path = self.private / "neuralhub_host.dll"
        path.rename(self.root / "host.dll")
        path.symlink_to(self.root / "host.dll")
        with self.assertRaisesRegex(ValueError, "Symlink"):
            preflight.inspect(self.exe, self.baseline)


if __name__ == "__main__":
    unittest.main()
