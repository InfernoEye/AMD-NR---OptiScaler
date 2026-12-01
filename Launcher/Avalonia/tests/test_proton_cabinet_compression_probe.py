"""Offline regression coverage for disposable Wine cabinet API probe."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "tools/proton_cabinet_compression_probe.py"
spec = importlib.util.spec_from_file_location("proton_cabinet_compression_probe", SCRIPT)
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class CabinetProbeTests(unittest.TestCase):
    def test_guest_markers_are_newline_delimited(self):
        self.assertIn(r'create_export=%d close_export=%d\n"', probe.PE_SOURCE)
        self.assertIn(r'calling CreateDecompressor\n"', probe.PE_SOURCE)
        self.assertIn("GetProcAddress(cabinet, \"CreateDecompressor\")", probe.PE_SOURCE)

    def test_export_presence_is_not_interpreted_as_functional(self):
        result = probe.evaluate(
            "CABINET_PROBE: loaded create_export=1 close_export=1\n",
            "", 0, False)
        self.assertTrue(result["passed"])
        self.assertEqual(result["status"], "create_export_present_not_invoked")
        functional = probe.evaluate(
            "CABINET_PROBE: loaded create_export=1 close_export=1\n",
            "", 0, True)
        self.assertFalse(functional["passed"])

    def test_exit_code_three_reports_missing_export_when_wine_hides_stdout(self):
        result = probe.evaluate("", "", 3, False)
        self.assertEqual(result["status"], "create_export_missing")
        self.assertFalse(result["passed"])
        self.assertIsNone(result["guest_stage"])

    def test_guest_marker_survives_suppressed_console_stdout(self):
        result = probe.evaluate("", "", 3, False, "create_export_missing")
        self.assertEqual(result["status"], "create_export_missing")
        self.assertEqual(result["guest_stage"], "create_export_missing")
        success = probe.evaluate("", "", 0, False, "create_export_present")
        self.assertEqual(success["status"], "create_export_present_not_invoked")
        self.assertTrue(success["passed"])
        called = probe.evaluate("", "", 0, True, "create_decompressor_call_passed")
        self.assertEqual(called["status"], "create_decompressor_call_passed")
        self.assertTrue(called["passed"])

    def test_true_decompression_required_not_memcpy_stub(self):
        actual = probe.evaluate("", "", 0, False, "roundtrip_verified", True)
        self.assertEqual(actual["status"], "roundtrip_verified")
        self.assertTrue(actual["passed"])
        copy_stub = probe.evaluate("", "", 8, False,
                                   "roundtrip_stub_or_no_compression", True)
        self.assertFalse(copy_stub["passed"])
        self.assertEqual(copy_stub["status"], "roundtrip_stub_or_no_compression")
        absent = probe.evaluate("", "", 3, False, "create_export_missing", True)
        self.assertFalse(absent["passed"])
        self.assertEqual(absent["status"], "create_export_missing")

    def test_roundtrip_uses_both_apis_and_compares_bytes(self):
        for marker in ('GetProcAddress(cabinet, "CreateCompressor")',
                       'GetProcAddress(cabinet, "Compress")',
                       'GetProcAddress(cabinet, "Decompress")',
                       'compressed_size >= sizeof(input)',
                       'memcmp(input, decoded, sizeof(input))',
                       'write_probe_marker("roundtrip_verified")'):
            self.assertIn(marker, probe.PE_SOURCE)
        with self.assertRaisesRegex(ValueError, "Choose only one"):
            probe.probe(Path("/missing/proton"), call_api=True, roundtrip=True)

    def test_stub_abort_overrides_parent_success(self):
        result = probe.evaluate(
            "CABINET_PROBE: loaded create_export=1 close_export=1\n",
            "wine: Call from 0x... to unimplemented function cabinet.dll.CreateDecompressor, aborting\n",
            0, True)
        self.assertEqual(result["status"], "wine_unimplemented_api")
        self.assertFalse(result["passed"])
        self.assertIn("cabinet.dll.CreateDecompressor", result["unimplemented_api_lines"][0])

    def test_missing_export_and_bad_call(self):
        missing = probe.evaluate(
            "CABINET_PROBE: loaded create_export=0 close_export=0\n",
            "", 3, False)
        self.assertEqual(missing["status"], "create_export_missing")
        failed = probe.evaluate(
            "CABINET_PROBE: CreateDecompressor returned=0 last_error=50 handle=(nil)\n"
            "CABINET_PROBE: loaded create_export=1 close_export=1\n",
            "", 4, True)
        self.assertEqual(failed["status"], "create_decompressor_call_failed")

    def test_compile_failure_never_launches_proton(self):
        from subprocess import CompletedProcess
        with tempfile.TemporaryDirectory() as work:
            runner = Path(work) / "proton"
            runner.write_text("#!/bin/sh\n")
            runner.chmod(0o755)
            with (patch.object(probe.shutil, "which", return_value="/usr/bin/winegcc"),
                  patch.object(probe.subprocess, "run",
                               return_value=CompletedProcess([], 1, "", "compile error")) as run):
                with self.assertRaisesRegex(ValueError, "compilation failed"):
                    probe.probe(runner)
                run.assert_called_once()

    def test_rejects_bad_timeout(self):
        with self.assertRaisesRegex(ValueError, "Timeout must"):
            probe.probe(Path("/missing/proton"), timeout=5)


if __name__ == "__main__":
    unittest.main()
