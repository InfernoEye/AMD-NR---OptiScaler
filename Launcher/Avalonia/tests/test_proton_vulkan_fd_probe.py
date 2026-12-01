"""Safeguards for isolated Windows Vulkan extension visibility probe."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "tools/proton_vulkan_fd_probe.py"
spec = importlib.util.spec_from_file_location("proton_vulkan_fd_probe", SCRIPT)
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class VulkanFdProbeTests(unittest.TestCase):
    def test_guest_checks_real_vulkan_device_extension_not_host_strings(self):
        src = probe.PROBE_C
        for symbol in ("vkCreateInstance", "vkEnumeratePhysicalDevices",
                       "vkEnumerateDeviceExtensionProperties", "VK_KHR_external_memory_fd"):
            self.assertIn(symbol, src)
        self.assertIn('"vulkan-fd-status.txt"', src)
        self.assertNotIn("D3D12CreateDevice", src)

    def test_proton_runs_in_fresh_compatdata(self):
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
                        env = kwargs["env"]
                        compat = Path(env["STEAM_COMPAT_DATA_PATH"])
                        self.assertTrue(compat.is_dir())
                        self.assertEqual(env["WINEPREFIX"], str(compat / "pfx"))
                        self.assertEqual(env["SteamAppId"], "0")
                        (Path(command[2]).parent / "vulkan-fd-status.txt").write_text(
                            "exposed: VK_KHR_external_memory_fd\n")
                    return result
                run.side_effect = fake_run
                report = probe.probe(runner)
                self.assertTrue(report["vulkan_fd_exposed_to_guest"])
                self.assertTrue(report["temporary_prefix"])
                self.assertFalse(report["game_files_modified"])
                self.assertEqual(run.call_count, 2)

    def test_hidden_extension_is_not_mislabeled_as_supported(self):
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
                        (Path(command[2]).parent / "vulkan-fd-status.txt").write_text(
                            "hidden: VK_KHR_external_memory_fd\n")
                    return result
                run.side_effect = fake_run
                report = probe.probe(runner)
                self.assertFalse(report["vulkan_fd_exposed_to_guest"])
                self.assertEqual(report["status"], "hidden: VK_KHR_external_memory_fd")


if __name__ == "__main__":
    unittest.main()
