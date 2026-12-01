"""Validated hardware HIP GPU selection across RDNA/CDNA families."""
from pathlib import Path
import sys
import subprocess
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import hip_gpu_arch as arches


class HipGpuArchTests(unittest.TestCase):
    def test_detects_actual_rocm_gpu_agents_and_deduplicates(self):
        report = """
Agent 1
  Name:                    gfx000
Agent 2
  Name:                    gfx1030
Agent 3
  Name:                    gfx1100
Agent 4
  Name:                    gfx1100
Agent 5
  Name:                    gfx1201
"""
        self.assertEqual(arches.parse_rocminfo(report),
                         ("gfx1030", "gfx1100", "gfx1201"))

    def _render_node(self, drm, devices, node, bdf, primary):
        physical = devices / bdf
        physical.mkdir(parents=True, exist_ok=True)
        (physical / "vendor").write_text("0x1002\n")
        (physical / "boot_vga").write_text("1\n" if primary else "0\n")
        link = drm / node
        link.mkdir(parents=True)
        (link / "device").symlink_to(physical, target_is_directory=True)

    def test_automatic_gpu_matches_primary_pci_to_rocm_agent(self):
        report = """
Agent 1
  Name: x86-64
  Device Type: CPU
Agent 2
  Name: gfx1030
  Device Type: GPU
  BDFID: 256
Agent 3
  Name: gfx1100
  Device Type: GPU
  BDFID: 768
"""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            drm = root / "drm"
            drm.mkdir()
            physical = root / "pci"
            self._render_node(drm, physical, "renderD128", "0000:01:00.0", False)
            self._render_node(drm, physical, "renderD129", "0000:03:00.0", True)
            with patch.object(arches.subprocess, "run",
                              return_value=subprocess.CompletedProcess(
                                  ["rocminfo"], 0, report, "")):
                result = arches.select_local_gpu(drm_root=drm, env={})
        self.assertEqual(result["arch"], "gfx1100")
        self.assertEqual(result["pci"], "0000:03:00.0")
        self.assertEqual(result["selection"], "linux_drm_rocm_pci_match")

    def test_single_rocm_amd_gpu_rejects_non_amd_vulkan_graphics(self):
        rocminfo = """
Agent 2
  Name: gfx1030
  Device Type: GPU
  BDFID: 256
"""
        vulkan = """GPU0:
  vendorID = 0x10de
  deviceID = 0x2204
"""
        def run(command, **_kwargs):
            output = rocminfo if command[0] == "rocminfo" else vulkan
            return subprocess.CompletedProcess(command, 0, output, "")

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            drm = root / "drm"
            drm.mkdir()
            self._render_node(drm, root / "pci", "renderD128",
                              "0000:01:00.0", True)
            with patch.object(arches.subprocess, "run", side_effect=run):
                with self.assertRaisesRegex(ValueError, "not AMD"):
                    arches.select_local_gpu(drm_root=drm, env={})

    def test_single_rocm_amd_gpu_without_vulkan_still_auto_selects(self):
        report = """
Agent 2
  Name: gfx1030
  Device Type: GPU
  BDFID: 256
"""
        def run(command, **_kwargs):
            if command[0] == "vulkaninfo":
                raise FileNotFoundError("vulkaninfo")
            return subprocess.CompletedProcess(command, 0, report, "")

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            drm = root / "drm"
            drm.mkdir()
            self._render_node(drm, root / "pci", "renderD128",
                              "0000:01:00.0", True)
            with patch.object(arches.subprocess, "run", side_effect=run):
                selected = arches.select_local_gpu(drm_root=drm, env={})
        self.assertEqual(selected["pci"], "0000:01:00.0")
        self.assertEqual(selected["arch"], "gfx1030")

    def test_dri_prime_automatically_selects_discrete_secondary_gpu(self):
        report = """
Agent 2
  Name: gfx1030
  Device Type: GPU
  BDFID: 256
Agent 3
  Name: gfx1201
  Device Type: GPU
  BDFID: 768
"""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            drm = root / "drm"
            drm.mkdir()
            pci = root / "pci"
            self._render_node(drm, pci, "renderD128", "0000:01:00.0", True)
            self._render_node(drm, pci, "renderD129", "0000:03:00.0", False)
            with patch.object(arches.subprocess, "run",
                              return_value=subprocess.CompletedProcess(
                                  ["rocminfo"], 0, report, "")):
                result = arches.select_local_gpu(drm_root=drm, env={"DRI_PRIME": "1"})
        self.assertEqual(result["arch"], "gfx1201")
        self.assertEqual(result["pci"], "0000:03:00.0")

    def test_unmatched_gpu_is_error_not_silent_device_zero(self):
        report = """
Agent 2
  Name: gfx1030
  Device Type: GPU
  BDFID: 256
"""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            drm = root / "drm"
            drm.mkdir()
            self._render_node(drm, root / "pci", "renderD128", "0000:03:00.0", True)
            with patch.object(arches.subprocess, "run",
                              return_value=subprocess.CompletedProcess(
                                  ["rocminfo"], 0, report, "")):
                with self.assertRaisesRegex(ValueError, "does not match"):
                    arches.select_local_gpu(drm_root=drm, env={})

    def test_vulkan_gpu0_matches_correct_amd_pci_before_boot_gpu(self):
        devices = [
            {"pci": "0000:01:00.0", "boot_vga": True, "device_id": "0x73bf"},
            {"pci": "0000:03:00.0", "boot_vga": False, "device_id": "0x744c"},
        ]
        vulkan = """
GPU0:
  vendorID   = 0x1002
  deviceID   = 0x744c
  deviceName = AMD Radeon RX 7900 XTX
GPU1:
  vendorID   = 0x1002
  deviceID   = 0x73bf
"""
        with patch.object(arches.subprocess, "run",
                          return_value=subprocess.CompletedProcess(
                              ["vulkaninfo", "--summary"], 0, vulkan, "")):
            selected = arches._selected_pci(devices, env={})
        self.assertEqual(selected, "0000:03:00.0")

    def test_explicit_dri_prime_pci_precedes_vulkan_default_order(self):
        devices = [
            {"pci": "0000:01:00.0", "boot_vga": True, "device_id": "0x73bf"},
            {"pci": "0000:03:00.0", "boot_vga": False, "device_id": "0x744c"},
        ]
        with patch.object(arches.subprocess, "run") as call:
            selected = arches._selected_pci(
                devices, env={"DRI_PRIME": "pci-0000_03_00_0"})
        self.assertEqual(selected, "0000:03:00.0")
        call.assert_not_called()

    def test_duplicated_vulkan_device_ids_do_not_guess_pci(self):
        devices = [
            {"pci": "0000:01:00.0", "boot_vga": False, "device_id": "0x73bf"},
            {"pci": "0000:03:00.0", "boot_vga": False, "device_id": "0x73bf"},
        ]
        vulkan = """GPU0:
 vendorID = 0x1002
 deviceID = 0x73bf
"""
        with patch.object(arches.subprocess, "run",
                          return_value=subprocess.CompletedProcess(
                              ["vulkaninfo", "--summary"], 0, vulkan, "")):
            with self.assertRaisesRegex(ValueError, "uniquely matched"):
                arches._selected_pci(devices, env={})

    def test_non_amd_vulkan_gpu_cannot_silently_select_amd_boot_gpu(self):
        devices = [
            {"pci": "0000:01:00.0", "boot_vga": True, "device_id": "0x73bf"},
            {"pci": "0000:03:00.0", "boot_vga": False, "device_id": "0x744c"},
        ]
        vulkan = """GPU0:
  vendorID = 0x10de
  deviceID = 0x2204
  deviceName = NVIDIA
"""
        with patch.object(arches.subprocess, "run",
                          return_value=subprocess.CompletedProcess(
                              ["vulkaninfo", "--summary"], 0, vulkan, "")):
            with self.assertRaisesRegex(ValueError, "not AMD"):
                arches._selected_pci(devices, env={})

    def test_explicit_dri_prime_pci_remains_authoritative_with_other_vulkan_gpu(self):
        devices = [
            {"pci": "0000:01:00.0", "boot_vga": True, "device_id": "0x73bf"},
            {"pci": "0000:03:00.0", "boot_vga": False, "device_id": "0x744c"},
        ]
        with patch.object(arches.subprocess, "run") as process:
            self.assertEqual(
                arches._selected_pci(devices, env={"DRI_PRIME": "pci-0000_03_00_0"}),
                "0000:03:00.0")
        process.assert_not_called()

    def test_identical_gpus_without_bdf_are_not_treated_as_one(self):
        report = """
Agent 1
  Name: gfx1030
  Device Type: GPU
Agent 2
  Name: gfx1030
  Device Type: GPU
"""
        with tempfile.TemporaryDirectory() as temp:
            drm = Path(temp) / "drm"
            drm.mkdir()
            with patch.object(arches.subprocess, "run",
                              return_value=subprocess.CompletedProcess(
                                  ["rocminfo"], 0, report, "")):
                with self.assertRaisesRegex(ValueError, "uniquely identify"):
                    arches.select_local_gpu(drm_root=drm, env={})

    def test_partially_missing_bdf_fails_closed_even_with_one_matched_gpu(self):
        report = """
Agent 2
  Name: gfx1030
  Device Type: GPU
  BDFID: 256
Agent 3
  Name: gfx1100
  Device Type: GPU
"""
        with tempfile.TemporaryDirectory() as temp:
            drm = Path(temp) / "drm"
            drm.mkdir()
            self._render_node(drm, Path(temp) / "pci", "renderD128",
                              "0000:01:00.0", True)
            with patch.object(arches.subprocess, "run",
                              return_value=subprocess.CompletedProcess(
                                  ["rocminfo"], 0, report, "")):
                with self.assertRaisesRegex(ValueError, "metadata is incomplete"):
                    arches.select_local_gpu(drm_root=drm, env={})

    def test_one_gpu_without_bdf_uses_sole_device_safely(self):
        report = """
Agent 1
  Name: x86-64
  Device Type: CPU
Agent 2
  Name: gfx1100
  Device Type: GPU
"""
        with tempfile.TemporaryDirectory() as temp:
            drm = Path(temp) / "drm"
            drm.mkdir()
            with patch.object(arches.subprocess, "run",
                              return_value=subprocess.CompletedProcess(
                                  ["rocminfo"], 0, report, "")):
                self.assertEqual(
                    arches.select_local_gpu(drm_root=drm, env={}),
                    {"arch": "gfx1100", "pci": None,
                     "selection": "sole_rocm_gpu"})

    def test_pci_less_single_gpu_still_rejects_non_amd_vulkan_gpu(self):
        rocminfo = """
Agent 2
  Name: gfx1100
  Device Type: GPU
"""
        vulkan = """GPU0:
  vendorID = 0x8086
  deviceID = 0x9a49
"""
        def run(command, **_kwargs):
            output = rocminfo if command[0] == "rocminfo" else vulkan
            return subprocess.CompletedProcess(command, 0, output, "")

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            drm = root / "drm"
            drm.mkdir()
            self._render_node(drm, root / "pci", "renderD128",
                              "0000:01:00.0", True)
            with patch.object(arches.subprocess, "run", side_effect=run):
                with self.assertRaisesRegex(ValueError, "not AMD"):
                    arches.select_local_gpu(drm_root=drm, env={})

    def test_pci_less_gpu_cannot_be_mapped_to_multiple_render_nodes(self):
        report = """
Agent 2
  Name: gfx1030
  Device Type: GPU
"""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            drm = root / "drm"
            drm.mkdir()
            self._render_node(drm, root / "pci", "renderD128", "0000:01:00.0", True)
            self._render_node(drm, root / "pci", "renderD129", "0000:03:00.0", False)
            with patch.object(arches.subprocess, "run",
                              return_value=subprocess.CompletedProcess(
                                  ["rocminfo"], 0, report, "")):
                with self.assertRaisesRegex(ValueError, "multiple graphics devices"):
                    arches.select_local_gpu(drm_root=drm, env={})

    def test_multi_family_exact_target_acceptance(self):
        for gpu in ("gfx906", "gfx908", "gfx90a", "gfx942",
                    "gfx1010", "gfx1030", "gfx1035", "gfx1100",
                    "gfx1101", "gfx1102", "gfx1200", "gfx1201"):
            with self.subTest(gpu=gpu):
                self.assertEqual(arches.choose("auto", available=(gpu,)), gpu)
                self.assertEqual(arches.choose(gpu, available=("gfx1030", gpu)), gpu)

    def test_invalid_or_unlisted_targets_rejected(self):
        for target in ("gfx000", "gfx10300", "gfx1201foo",
                       "--offload-arch=gfx1100", "gfx1100:xnack+",
                       "../../gfx1030", "gfx9000;touch /tmp/foo"):
            with self.subTest(target=target):
                with self.assertRaises(ValueError):
                    arches.choose(target, available=("gfx1030",))
        with self.assertRaisesRegex(ValueError, "not reported"):
            arches.choose("gfx1100", available=("gfx1030",))

    def test_multi_gpu_auto_selection_is_explicitly_ambiguous(self):
        with self.assertRaisesRegex(ValueError, "Multiple ROCm GPU architectures"):
            arches.choose("auto", available=("gfx1030", "gfx1100"))
        self.assertEqual(arches.choose("gfx1100",
                                       available=("gfx1030", "gfx1100")), "gfx1100")

    def test_rocminfo_absence_and_failure_are_not_mislabeled_as_supported(self):
        with patch.object(arches.subprocess, "run",
                          side_effect=FileNotFoundError("rocminfo")):
            with self.assertRaisesRegex(ValueError, "Cannot query"):
                arches.discover()
        with patch.object(arches.subprocess, "run",
                          return_value=subprocess.CompletedProcess(
                              ["rocminfo"], 4, "", "error")):
            with self.assertRaisesRegex(ValueError, "ROCm GPU query failed"):
                arches.discover()

    def test_bounded_report_and_discovery_timeout(self):
        with self.assertRaisesRegex(ValueError, "bounded size"):
            arches.parse_rocminfo("X" * (1024 * 1024 + 1))
        with self.assertRaisesRegex(ValueError, "permitted range"):
            arches.discover(timeout=999)

    def test_unicode_and_unrelated_rocminfo_names_are_not_fabricated_targets(self):
        self.assertEqual(arches.parse_rocminfo(
            "Marketing Name: AMD Radeon RX 7900 XTX\nName: gfx000\n"),
            ())
        with self.assertRaisesRegex(ValueError, "No compatible HIP GPU"):
            arches.choose("auto", available=())


if __name__ == "__main__":
    unittest.main()
