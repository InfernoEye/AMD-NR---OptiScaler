"""Tests for fail-closed, opt-in and isolated D3D12/HIP diagnostics."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "tools/proton_d3d12_hip_probe.py"
spec = importlib.util.spec_from_file_location("proton_d3d12_hip_probe", SCRIPT)
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class D3D12HipProbeTests(unittest.TestCase):
    def test_guest_calls_and_stages(self):
        src = probe.PE_C
        for symbol in ("D3D12CreateDevice", "ID3D12Device_CreateCommittedResource",
                       "ID3D12Device_CreateSharedHandle", "hipImportExternalMemory",
                       "hipExternalMemoryGetMappedBuffer", "hipMemcpy",
                       "hipDestroyExternalMemory", "d3d12-hip-stage.txt"):
            self.assertIn(symbol, src)
        self.assertIn("D3D12_HEAP_FLAG_SHARED", src)
        self.assertIn("#define INITGUID\n#include <windows.h>", src)
        self.assertIn("&IID_ID3D12Device", src)
        self.assertIn("&IID_ID3D12Resource", src)
        self.assertIn("hipExternalMemoryHandleTypeD3D12Resource", src)
        self.assertIn("HIP imported buffer readback mismatch", src)
        self.assertIn("external.size = allocation_bytes;", src)
        self.assertIn("const unsigned long long allocation_bytes = 65536;", src)
        self.assertNotIn("ID3D12Device_GetResourceAllocationInfo(", src)

    def test_hip_import_requires_verified_package_before_processes(self):
        with tempfile.TemporaryDirectory() as work:
            runner = Path(work) / "proton"
            runner.write_text("#!/bin/sh\n")
            runner.chmod(0o755)
            with patch.object(probe.subprocess, "run") as run:
                with self.assertRaisesRegex(ValueError, "requires --package"):
                    probe.probe(runner, import_hip=True)
                run.assert_not_called()

    def test_stage_validation_and_disposable_compatdata(self):
        with tempfile.TemporaryDirectory() as work:
            runner = Path(work) / "proton"
            runner.write_text("#!/bin/sh\n")
            runner.chmod(0o755)
            with (patch.object(probe.shutil, "which", return_value="/usr/bin/winegcc"),
                  patch.object(probe.subprocess, "run") as run):
                def fake_run(command, **kwargs):
                    result = type("Result", (), {"returncode": 0, "stdout": "", "stderr": ""})()
                    if "winegcc" in command[0]:
                        Path(command[command.index("-o") + 1]).write_bytes(b"MZok")
                    else:
                        self.assertEqual(command[0], str(runner))
                        self.assertEqual(command[1], "run")
                        self.assertNotIn("--import-hip", command)
                        env = kwargs["env"]
                        compat = Path(env["STEAM_COMPAT_DATA_PATH"])
                        self.assertTrue(compat.is_dir())
                        self.assertEqual(env["WINEPREFIX"], str(compat / "pfx"))
                        self.assertEqual(env["SteamAppId"], "0")
                        (Path(command[2]).parent / "d3d12-hip-stage.txt").write_text(
                            "D3D12 shared handle passed: 0\n")
                    return result
                run.side_effect = fake_run
                report = probe.probe(runner)
                self.assertTrue(report["passed"])
                self.assertFalse(report["import_hip_requested"])
                self.assertTrue(report["temporary_prefix"])
                self.assertFalse(report["game_files_modified"])
                self.assertEqual(run.call_count, 2)

    def test_early_stage_never_passes_even_with_zero_exit(self):
        with tempfile.TemporaryDirectory() as work:
            runner = Path(work) / "proton"
            runner.write_text("#!/bin/sh\n")
            runner.chmod(0o755)
            with (patch.object(probe.shutil, "which", return_value="/usr/bin/winegcc"),
                  patch.object(probe.subprocess, "run") as run):
                def fake_run(command, **kwargs):
                    result = type("Result", (), {"returncode": 0, "stdout": "", "stderr": ""})()
                    if "winegcc" in command[0]:
                        Path(command[command.index("-o") + 1]).write_bytes(b"MZok")
                    else:
                        (Path(command[2]).parent / "d3d12-hip-stage.txt").write_text(
                            "CreateSharedHandle: -1\n")
                    return result
                run.side_effect = fake_run
                report = probe.probe(runner)
                self.assertFalse(report["passed"])
                self.assertEqual(report["stage"], "CreateSharedHandle: -1")


if __name__ == "__main__":
    unittest.main()
