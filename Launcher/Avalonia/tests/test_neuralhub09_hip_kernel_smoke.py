"""The original gfx1030 kernel acceptance test never claims proprietary NR."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import subprocess

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import neuralhub09_hip_kernel_smoke as smoke


class MultiGpuKernelSmokeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.proton = self.root / "proton"
        self.proton.write_text("#!/bin/sh\n")
        self.proton.chmod(0o755)
        self.package = self.root / "package"
        self.package.mkdir()
        self.dll = self.package / "amdhip64_7.dll"
        self.dll.write_bytes(b"MZ" + b"fake bridge")
        self.unix = self.package / "x86_64-unix/amdhip64_7.so"
        self.unix.parent.mkdir()
        self.unix.write_bytes(b"\x7fELF" + b"fake Unix bridge")
        self.hip = self.package / "rocm/lib/libamdhip64.so.7"
        self.hip.parent.mkdir(parents=True)
        self.hip.write_bytes(b"\x7fELF" + b"fake HIP library")

    def test_guest_calls_real_bridge_module_exports_and_validates_kernel_output(self):
        for name in ("hipModuleLoadData", "hipModuleGetFunction", "hipModuleLaunchKernel",
                     "hipDeviceSynchronize", "hipMemcpy", "hipModuleUnload"):
            self.assertIn(name, smoke.GUEST)
        self.assertIn("hipModuleLoadData(selected GPU HSACO)", smoke.GUEST)
        self.assertIn("hipDeviceGetPCIBusId", smoke.GUEST)
        self.assertIn("hipSetDevice(selected PCI GPU)", smoke.GUEST)
        self.assertNotIn('GetProcAddress(h, "hipModuleLoad")', smoke.GUEST)
        self.assertIn("object_size > 16 * 1024 * 1024", smoke.GUEST)
        self.assertIn("host[i] != seed + i * 7u", smoke.GUEST)
        self.assertIn("amdnr_hip_compute", smoke.KERNEL)
        self.assertIn("blockIdx.x", smoke.KERNEL)
        self.assertIn("HIP PE module launch and readback passed", smoke.GUEST)

    def test_wrong_gpu_arch_refused_without_compiling(self):
        with (patch.object(smoke.hip_gpu_arch, "select_local_gpu",
                           return_value={"arch": "gfx1030", "pci": "0000:03:00.0",
                                         "selection": "linux_drm_rocm_pci_match"}),
              patch.object(smoke.subprocess, "run") as process):
            with self.assertRaisesRegex(ValueError, "does not match"):
                smoke.probe(self.proton, self.package, gpu_arch="gfx1100")
            process.assert_not_called()

    def test_bridge_verification_occurs_before_any_compiler(self):
        with (patch.object(smoke.hip_gpu_arch, "select_local_gpu", return_value={"arch": "gfx1030", "pci": "0000:03:00.0", "selection": "linux_drm_rocm_pci_match"}),
              patch.object(smoke, "verify_package", side_effect=ValueError("not verified")),
              patch.object(smoke.subprocess, "run") as process):
            with self.assertRaisesRegex(ValueError, "not verified"):
                smoke.probe(self.proton, self.package)
            process.assert_not_called()

    def test_missing_toolchain_fails_before_subprocess(self):
        with (patch.object(smoke.hip_gpu_arch, "select_local_gpu", return_value={"arch": "gfx1030", "pci": "0000:03:00.0", "selection": "linux_drm_rocm_pci_match"}),
              patch.object(smoke, "verify_package",
                           return_value=(self.dll, self.unix, self.hip)),
              patch.object(smoke.shutil, "which", return_value=None),
              patch.object(smoke.subprocess, "run") as process):
            with self.assertRaisesRegex(ValueError, "hipcc and winegcc"):
                smoke.probe(self.proton, self.package)
            process.assert_not_called()

    def _fake_subprocess(self, command, **kwargs):
        if command[0] == "hipcc":
            output = Path(command[command.index("-o") + 1])
            output.write_bytes(b"\x7fELF" + b"compiled gfx1030 HSACO")
            self.assertIn("--offload-arch=gfx1030", command)
        elif command[0] == "winegcc":
            output = Path(command[command.index("-o") + 1])
            output.write_bytes(b"MZ" + b"compiled PE")
        else:
            self.assertEqual(command[0], str(self.proton))
            self.assertEqual(command[1], "run")
            self.assertIn("kernel.hsaco", command[3])
            self.assertIn("Z:", command[3])
            self.assertEqual(command[4], "0000:03:00.0")
            env = kwargs["env"]
            self.assertEqual(env["WINEDLLOVERRIDES"], "amdhip64_7=b,n")
            self.assertEqual(env["SteamAppId"], "0")
            self.assertTrue(Path(env["STEAM_COMPAT_DATA_PATH"]).is_dir())
            self.assertNotEqual(env["STEAM_COMPAT_DATA_PATH"], str(self.root))
            (Path(kwargs["cwd"]) / "hip7-kernel-stage.txt").write_text(
                "HIP PE module launch and readback passed: 0\n")
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    def test_successful_guest_stage_is_hardware_gate_not_neuralhub_success(self):
        with (patch.object(smoke.hip_gpu_arch, "select_local_gpu", return_value={"arch": "gfx1030", "pci": "0000:03:00.0", "selection": "linux_drm_rocm_pci_match"}),
              patch.object(smoke, "verify_package",
                           return_value=(self.dll, self.unix, self.hip)),
              patch.object(smoke.shutil, "which", return_value="/usr/bin/hipcc"),
              patch.object(smoke.subprocess, "run", side_effect=self._fake_subprocess) as run):
            report = smoke.probe(self.proton, self.package)
        self.assertEqual(run.call_count, 3)
        self.assertTrue(report["passed"])
        self.assertTrue(report["hip_kernel_execution_verified"])
        self.assertFalse(report["neuralhub_rendering_verified"])
        self.assertFalse(report["game_files_modified"])
        self.assertEqual(report["gpu_pci"], "0000:03:00.0")
        self.assertTrue(report["temporary_prefix"])

    def test_zero_return_code_without_matching_guest_stage_is_not_pass(self):
        def fake_process(command, **kwargs):
            if command[0] == "hipcc":
                Path(command[command.index("-o") + 1]).write_bytes(b"\x7fELFfake")
            if command[0] == "winegcc":
                Path(command[command.index("-o") + 1]).write_bytes(b"MZfake")
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")
        with (patch.object(smoke.hip_gpu_arch, "select_local_gpu", return_value={"arch": "gfx1030", "pci": "0000:03:00.0", "selection": "linux_drm_rocm_pci_match"}),
              patch.object(smoke, "verify_package",
                           return_value=(self.dll, self.unix, self.hip)),
              patch.object(smoke.shutil, "which", return_value="/usr/bin/hipcc"),
              patch.object(smoke.subprocess, "run", side_effect=fake_process)):
            report = smoke.probe(self.proton, self.package)
        self.assertFalse(report["passed"])
        self.assertFalse(report["hip_kernel_execution_verified"])


if __name__ == "__main__":
    unittest.main()
