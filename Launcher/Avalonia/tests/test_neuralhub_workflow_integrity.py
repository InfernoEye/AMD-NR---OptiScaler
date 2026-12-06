"""Regression tests for workflow identity, compatibility and diagnostics."""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import amdnr_launcher
from launcher_operation_log import record_operation
from tools import neuralhub09_linux_prepare as linux


class WorkflowIntegrityTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()

    def test_native_source_change_invalidates_bundle(self):
        hip = self.root / "libamdhip64.so.7"
        hip.write_bytes(b"\x7fELF native fixture")
        dep = self.root / "libwim.so.15"
        dep.write_bytes(b"\x7fELF dependency")
        bundle = self.root / "bundle"
        bundle.mkdir()
        def info(path):
            return {"source": str(path), "source_sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
        (bundle / "linux-compatibility.json").write_text(json.dumps({
            "native_hip": str(hip), "hip_dependencies": {"libamdhip64.so.7": info(hip)},
            "lzms_dependencies": {"libwim.so.15": info(dep)}}))
        self.assertEqual(linux.verify_native_source(bundle, hip), hip)
        dep.write_bytes(b"updated dependency")
        with self.assertRaisesRegex(ValueError, "Repeat step 1"):
            linux.verify_native_source(bundle, hip)

    def test_operation_log_records_failure_and_progress(self):
        root = self.root / "logs"
        with redirect_stderr(io.StringIO()) as console:
            with self.assertRaisesRegex(ValueError, "failure"):
                with record_operation(root, "install", exe=self.root/"game.exe") as path:
                    print("deployment stage", file=sys.stderr)
                    raise ValueError("failure")
        self.assertIn("Operation log:", console.getvalue())
        contents = path.read_text()
        self.assertIn("deployment stage", contents)
        self.assertIn("FAILED: ValueError: failure", contents)
        self.assertNotIn("COMPLETED", contents)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_backend_protocol_reply_is_structured(self):
        with patch.object(sys, "argv", ["amdnr_launcher.py", "--backend-info-json"]), redirect_stdout(io.StringIO()) as output:
            self.assertEqual(amdnr_launcher.main(), 0)
        record = json.loads(output.getvalue())
        self.assertEqual(record["protocol"], 2)
        self.assertTrue(Path(record["backend"]).is_file())
        self.assertEqual(len(record["backend_sha256"]), 64)


if __name__ == "__main__":
    unittest.main()
