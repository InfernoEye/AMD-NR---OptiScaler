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
        self.assertIn("&IID_ID3D12Heap", src)
        self.assertIn("ID3D12Device_CreateHeap", src)
        self.assertIn('handle_details("resource", hr, handle, share_error)', src)
        self.assertIn('handle_details("heap", export_hr, heap_handle, GetLastError())', src)
        self.assertIn('d3d12-hip-handle-details.txt', src)
        self.assertIn('if (!import_hip) {', src)
        self.assertIn("hipExternalMemoryHandleTypeD3D12Resource", src)
        self.assertIn("HIP imported buffer readback mismatch", src)
        self.assertIn("d3d12_verify_hip_write(device, resource)", src)
        self.assertIn("ID3D12GraphicsCommandList_CopyBufferRegion", src)
        self.assertIn("ID3D12CommandQueue_ExecuteCommandLists", src)
        self.assertIn("ID3D12Fence_SetEventOnCompletion", src)
        self.assertIn("D3D12 readback mismatch", src)
        self.assertIn("D3D12 readback of HIP imported memory passed", src)
        self.assertIn("d3d12_write_shared_buffer(device, resource)", src)
        self.assertIn("ID3D12Resource_Map(upload", src)
        self.assertIn("memset(data, 0xa5, 16)", src)
        self.assertIn("ID3D12GraphicsCommandList_CopyBufferRegion(list, shared, 0, upload, 0, 16)", src)
        self.assertIn("HIP readback of D3D12 write mismatch", src)
        self.assertIn("Bidirectional D3D12 HIP shared buffer passed", src)
        self.assertIn("external.size = allocation_bytes;", src)
        self.assertIn("const unsigned long long allocation_bytes = 65536;", src)
        self.assertNotIn("ID3D12Device_GetResourceAllocationInfo(", src)

    def test_imported_d3d12_texture_uses_real_hip7_entrypoints(self):
        src = probe.PE_C
        self.assertIn("hipCreateTextureObject(imported D3D12 buffer)", src)
        self.assertIn("hipDestroyTextureObject(imported D3D12 buffer)", src)
        self.assertIn("resource_desc.res.pitch2D.devPtr = ptr", src)
        self.assertIn("resource_desc.resType = 3", src)
        self.assertIn("resource_desc.res.pitch2D.pitchInBytes = 512", src)
        self.assertIn("D3D12 imported HIP texture object and bidirectional buffer passed", src)
        self.assertIn("sizeof(hip_resource_desc) == 64", src)
        self.assertIn("sizeof(hip_texture_desc) == 64", src)

    def test_texture_from_import_requires_all_prior_interop_modes(self):
        with tempfile.TemporaryDirectory() as work:
            runner = Path(work) / "proton"
            runner.write_text("#!/bin/sh\\n")
            runner.chmod(0o755)
            with patch.object(probe.subprocess, "run") as run:
                for kwargs in (
                        {"texture_from_import": True},
                        {"texture_from_import": True, "import_hip": True},
                        {"texture_from_import": True, "import_hip": True,
                         "d3d12_readback": True}):
                    with self.subTest(kwargs=kwargs):
                        with self.assertRaisesRegex(ValueError, "requires --bidirectional"):
                            probe.probe(runner, **kwargs)
                run.assert_not_called()

    def test_texture_from_import_requires_verified_hip7_package(self):
        with tempfile.TemporaryDirectory() as work:
            runner = Path(work) / "proton"
            runner.write_text("#!/bin/sh\\n")
            runner.chmod(0o755)
            with patch.object(probe.subprocess, "run") as run:
                with self.assertRaisesRegex(ValueError, "requires --package"):
                    probe.probe(runner, texture_from_import=True,
                                bidirectional=True, d3d12_readback=True, import_hip=True)
                run.assert_not_called()

    def test_hip_import_requires_verified_package_before_processes(self):
        with tempfile.TemporaryDirectory() as work:
            runner = Path(work) / "proton"
            runner.write_text("#!/bin/sh\n")
            runner.chmod(0o755)
            with patch.object(probe.subprocess, "run") as run:
                with self.assertRaisesRegex(ValueError, "requires --package"):
                    probe.probe(runner, import_hip=True)
                run.assert_not_called()

    def test_d3d12_readback_must_enable_hip_import_before_compilation(self):
        with tempfile.TemporaryDirectory() as work:
            runner = Path(work) / "proton"
            runner.write_text("#!/bin/sh\n")
            runner.chmod(0o755)
            with patch.object(probe.subprocess, "run") as run:
                with self.assertRaisesRegex(ValueError, "requires --import-hip"):
                    probe.probe(runner, d3d12_readback=True)
                run.assert_not_called()

    def test_d3d12_readback_requires_package(self):
        with tempfile.TemporaryDirectory() as work:
            runner = Path(work) / "proton"
            runner.write_text("#!/bin/sh\n")
            runner.chmod(0o755)
            with patch.object(probe.subprocess, "run") as run:
                with self.assertRaisesRegex(ValueError, "requires --package"):
                    probe.probe(runner, import_hip=True, d3d12_readback=True)
                run.assert_not_called()

    def test_bidirectional_requires_both_prior_gpu_modes(self):
        with tempfile.TemporaryDirectory() as work:
            runner = Path(work) / "proton"
            runner.write_text("#!/bin/sh\n")
            runner.chmod(0o755)
            with patch.object(probe.subprocess, "run") as run:
                with self.assertRaisesRegex(ValueError, "requires --d3d12-readback"):
                    probe.probe(runner, bidirectional=True)
                with self.assertRaisesRegex(ValueError, "requires --d3d12-readback"):
                    probe.probe(runner, bidirectional=True, import_hip=True)
                run.assert_not_called()

    def test_bidirectional_requires_verified_package_before_processes(self):
        with tempfile.TemporaryDirectory() as work:
            runner = Path(work) / "proton"
            runner.write_text("#!/bin/sh\n")
            runner.chmod(0o755)
            with patch.object(probe.subprocess, "run") as run:
                with self.assertRaisesRegex(ValueError, "requires --package"):
                    probe.probe(runner, bidirectional=True,
                                d3d12_readback=True, import_hip=True)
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

    def test_verified_package_stages_private_vkd3d_without_hip_import(self):
        with tempfile.TemporaryDirectory() as work:
            runner = Path(work) / "proton"
            runner.write_text("#!/bin/sh\n")
            runner.chmod(0o755)
            package = Path(work) / "package"
            with (patch.object(probe, "verify_package",
                               return_value=(Path("/fake/amdhip64_7.dll"),
                                             Path("/fake/x86_64-unix/amdhip64_7.so"),
                                             Path("/fake/rocm/lib/libamdhip64.so.7"))),
                  patch.object(probe.shutil, "which", return_value="/usr/bin/winegcc"),
                  patch.object(probe.shutil, "copy2") as copied,
                  patch.object(probe.subprocess, "run") as run):
                def fake_run(command, **kwargs):
                    result = type("Result", (), {"returncode": 0, "stdout": "", "stderr": ""})()
                    if "winegcc" in command[0]:
                        Path(command[command.index("-o") + 1]).write_bytes(b"MZok")
                    else:
                        env = kwargs["env"]
                        self.assertEqual(env["WINEDLLOVERRIDES"], "d3d12=n,b;d3d12core=n,b")
                        self.assertNotIn("AMDNR_HIP_LIBRARY", env)
                        self.assertNotIn("--import-hip", command)
                        (Path(command[2]).parent / "d3d12-hip-stage.txt").write_text(
                            "D3D12 shared handle passed: 0\n")
                    return result
                run.side_effect = fake_run
                # These files must exist because package-provided DLLs are
                # checked before anything is copied or executed.
                package.mkdir()
                for name in ("d3d12.dll", "d3d12core.dll"):
                    (package / name).write_bytes(b"MZ")
                report = probe.probe(runner, package=package)
                self.assertTrue(report["passed"])
                self.assertTrue(report["private_vkd3d_requested"])
                self.assertFalse(report["import_hip_requested"])
                self.assertEqual(copied.call_count, 2)

    def test_missing_private_vkd3d_dll_fails_before_guest_start(self):
        with tempfile.TemporaryDirectory() as work:
            runner = Path(work) / "proton"
            runner.write_text("#!/bin/sh\n")
            runner.chmod(0o755)
            package = Path(work) / "package"
            package.mkdir()
            (package / "d3d12.dll").write_bytes(b"MZ")
            with (patch.object(probe, "verify_package",
                               return_value=(Path("/fake/amdhip64_7.dll"),
                                             Path("/fake/x86_64-unix/amdhip64_7.so"),
                                             Path("/fake/rocm/lib/libamdhip64.so.7"))),
                  patch.object(probe.shutil, "which", return_value="/usr/bin/winegcc"),
                  patch.object(probe.subprocess, "run") as run):
                with self.assertRaisesRegex(ValueError, "D3D12 DLL pair"):
                    probe.probe(runner, package=package)
                run.assert_not_called()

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
                            "CreateSharedHandle(resource): -1\n")
                        (Path(command[2]).parent / "d3d12-hip-handle-details.txt").write_text(
                            "resource hr=0x00000000 handle=0000000000000000 last_error=0\n"
                            "CreateHeap hr=0x00000000 handle=0000000000000050 last_error=0\n"
                            "heap hr=0x00000000 handle=0000000000000070 last_error=0\n")
                    return result
                run.side_effect = fake_run
                report = probe.probe(runner)
                self.assertFalse(report["passed"])
                self.assertEqual(report["stage"], "CreateSharedHandle(resource): -1")
                self.assertIn("resource hr=0x00000000", report["shared_handle_details"])
                self.assertIn("heap hr=0x00000000", report["shared_handle_details"])


if __name__ == "__main__":
    unittest.main()
