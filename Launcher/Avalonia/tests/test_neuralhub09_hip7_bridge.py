"""Dedicated 0.9 HIP7 binary build contract (never runs user games or vendor code)."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "tools/neuralhub09_hip7_bridge.py"
spec = importlib.util.spec_from_file_location("nh09_dedicated_hip7", SCRIPT)
hub = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hub)


class NeuralHub09DedicatedHip7Tests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.cache = self.root / "private-cache"
        self.cache.mkdir()
        self.cache_patcher = patch.object(hub.bridge, "cache_dir", return_value=self.cache)
        self.cache_patcher.start()
        self.addCleanup(self.cache_patcher.stop)

    def test_build_requires_approval_before_download_or_compiler(self):
        with patch.object(hub.bridge, "fetch_verified") as fetch:
            with self.assertRaisesRegex(ValueError, "approval"):
                hub.build()
            fetch.assert_not_called()

    def test_experimental_bridge_is_separate_and_does_not_stage_legacy_host(self):
        def extractor(archive, target):
            self.assertFalse(target.exists())
            src = target / hub.bridge.SOURCE_ROOT
            (src / "linux/bridge").mkdir(parents=True)
            (src / "linux/bridge/generate.py").write_text("generator")
            return src

        def rebuild(src):
            self.assertTrue(src.is_relative_to(self.cache))
            result = {}
            for name in hub.BINARIES.values():
                output = src / name
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_bytes(
                    (b"MZ" if name.endswith(".dll") else b"\x7fELF") +
                    b"\0" * 2048)
                result[name] = hub.bridge.file_hash(output)
            return {"binary_sha256": result, "exports": list(hub.EXPECTED)}

        original = self.root / "original-project"
        original.mkdir()
        with (patch.object(hub.os, "geteuid", return_value=1000),
              patch.object(hub.bridge, "fetch_verified", return_value=self.root / "release.tar.gz"),
              patch.object(hub.bridge, "safe_extract", side_effect=extractor),
              patch.object(hub.bridge, "rebuild_private_hip7_bridge", side_effect=rebuild),
              patch.object(hub, "inspect_pe", return_value={
                  "architecture": "x86_64", "exports": list(hub.EXPECTED)})):
            result = hub.build(approved=True)
            self.assertTrue(result["ready"])
            self.assertEqual(result["status"], "abi_exports_verified")
            self.assertFalse(result["neural_rendered_frames_verified"])
            self.assertFalse(result["model_import_verified"])
            second = hub.build(approved=True)
            self.assertEqual(second["status"], "abi_exports_verified")

        files = {path.name for path in hub.destination().iterdir()}
        self.assertEqual(files, {*hub.BINARIES, hub.RECEIPT})
        self.assertFalse((original / "d3d12.dll").exists())
        self.assertFalse((original / "amdhip64_7.dll").exists())

    def test_tampered_bridges_are_rejected_without_overwrite(self):
        dest = hub.destination()
        dest.mkdir()
        (dest / "unrelated.txt").write_text("preserve")
        with patch.object(hub.os, "geteuid", return_value=1000):
            with patch.object(hub.bridge, "fetch_verified") as fetch:
                with self.assertRaisesRegex(ValueError, "refusing overwrite"):
                    hub.build(approved=True)
                fetch.assert_not_called()
        self.assertEqual((dest / "unrelated.txt").read_text(), "preserve")

    def test_wrong_hip_export_set_never_counts_as_prepared(self):
        dest = hub.destination()
        dest.mkdir()
        report = {"schema": 1, "kind": "neuralhub09_dedicated_hip7",
                  "reviewed_source_sha256": hub.bridge.SHA256,
                  "reviewed_source_version": hub.bridge.VERSION,
                  "required_exports": list(hub.EXPECTED),
                  "binary_sha256": {name:"not-a-sha" for name in hub.BINARIES}}
        (dest / hub.RECEIPT).write_text(json.dumps(report))
        self.assertFalse(hub.status()["ready"])

    def test_no_bridge_created_by_read_only_status(self):
        report = hub.status()
        self.assertFalse(report["ready"])
        self.assertFalse(hub.destination().exists())


if __name__ == "__main__":
    unittest.main()
