"""Validated hardware HIP GPU selection across RDNA/CDNA families."""
from pathlib import Path
import sys
import subprocess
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
