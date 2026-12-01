"""Static/guard checks for the opt-in Wine/HIP smoke test."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "tools/hip7_wine_smoke.py"
spec = importlib.util.spec_from_file_location("hip7_wine_smoke", SCRIPT)
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)


class Hip7SmokeTests(unittest.TestCase):
    def test_program_exercises_windows_unix_gpu_roundtrip(self):
        code = smoke.SMOKE_C
        for symbol in ("hipInit", "hipGetDeviceCount", "hipSetDevice",
                       "hipMallocPitch", "hipMemset2D", "hipMemcpy2D", "hipFree"):
            self.assertIn('GetProcAddress(dll, "' + symbol + '")', code)
        self.assertIn("bytes[i] != 0x5a", code)
        self.assertIn("GetLastError()", code)
        self.assertIn('strcpy(slash + 1, "hip7-smoke-pass.txt")', code)
        self.assertIn('fopen(marker, "wb")', code)

    def test_extended_hip7_source_checks_all_neuralhub_exports(self):
        code = smoke.smoke_source(extended=True)
        for symbol in ("hipCreateTextureObject", "hipDestroyTextureObject",
                       "hipMallocPitch", "hipMemcpy2D", "hipMemset2D",
                       "hipMemset2DAsync", "hipMemsetD16Async"):
            self.assertIn('"' + symbol + '"', code)
        self.assertIn('resource.resType = 3;', code)
        self.assertIn('create_texture(&object, &resource, &texture, NULL)', code)
        self.assertIn('destroy_texture(object)', code)
        self.assertIn('hipDeviceSynchronize after D16 async', code)
        self.assertIn('hipMemsetD16Async readback mismatch', code)
        self.assertIn("hipMemcpy2D host->device pitched rows", code)
        self.assertIn("hipMemcpy2D device->host pitched rows", code)
        self.assertIn("hipMemcpy2D pitched row mismatch", code)
        self.assertIn("hipMemcpy2D touched host padding", code)
        self.assertIn('hip7-extended-status.txt', code)
        self.assertIn("GPU HIP7 extended round-trip", code)
        self.assertNotIn("GPU HIP7 extended round-trip", smoke.smoke_source())

    def test_windows_pe_dll_placed_beside_temporary_executable(self):
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertIn('shutil.copy2(dll, tmp / "amdhip64_7.dll")', source)
        self.assertNotIn('"WINEPATH": str(dll.parent)', source)
        self.assertIn('"WINEDLLOVERRIDES": "amdhip64_7=b,n"', source)
        self.assertIn('"WINEDLLPATH": str(unix.parent.parent)', source)
        self.assertNotIn('"WINEDLLPATH": str(unix.parent)', source)
        self.assertIn('"relevant_wine_log": selected[-35:]', source)

    def test_invalid_package_never_starts_wine(self):
        with tempfile.TemporaryDirectory() as work:
            with patch.object(smoke.subprocess, "run") as runner:
                with self.assertRaises((ValueError, FileNotFoundError)):
                    smoke.smoke(Path(work))
                runner.assert_not_called()

    def test_proton_entrypoint_uses_disposable_compatdata(self):
        with tempfile.TemporaryDirectory() as work:
            runner = Path(work) / "proton"
            runner.write_text("#!/bin/sh\\n")
            runner.chmod(0o755)
            with (
                patch.object(smoke, "validate_package",
                             return_value=(Path("/fake/amdhip64_7.dll"),
                                           Path("/fake/x86_64-unix/amdhip64_7.so"),
                                           Path("/fake/rocm/lib/libamdhip64.so.7"))),
                patch.object(smoke.shutil, "which", return_value="/usr/bin/winegcc"),
                patch.object(smoke.shutil, "copy2"),
                patch.object(smoke.subprocess, "run") as run,
            ):
                def fake_run(command, **kwargs):
                    result = type("Result", (), {})()
                    result.returncode = 0
                    result.stdout = ""  # Proton may swallow guest stdout.
                    result.stderr = ""
                    if "winegcc" in command[0]:
                        target = Path(command[command.index("-o") + 1])
                        target.write_bytes(b"MZ" + b"test")
                    else:
                        self.assertEqual(command[0], str(runner))
                        self.assertEqual(command[1], "run")
                        env = kwargs["env"]
                        self.assertTrue(env["STEAM_COMPAT_DATA_PATH"].endswith("/compatdata"))
                        self.assertTrue(Path(env["STEAM_COMPAT_DATA_PATH"]).is_dir())
                        self.assertEqual(env["WINEPREFIX"],
                                         str(Path(env["STEAM_COMPAT_DATA_PATH"]) / "pfx"))
                        self.assertEqual(env["WINEDLLPATH"], "/fake")
                        self.assertEqual(env["WINEDLLOVERRIDES"], "amdhip64_7=b,n")
                        self.assertEqual(env["SteamAppId"], "0")
                        self.assertIn("/fake/rocm/lib", env["LD_LIBRARY_PATH"])
                        (Path(command[2]).parent / "hip7-smoke-pass.txt").write_text(
                            "PASS: Wine PE -> Unix HIP -> GPU 2D round-trip\n")
                    return result
                run.side_effect = fake_run
                report = smoke.smoke(Path(work), proton=runner)
                self.assertTrue(report["passed"])
                self.assertTrue(report["gpu_validation_marker"])
                self.assertFalse(report["stdout_pass"])
                self.assertEqual(report["proton"], str(runner))
                self.assertEqual(run.call_count, 2)

    def test_extended_mode_does_not_accept_old_basic_marker(self):
        with tempfile.TemporaryDirectory() as work:
            runner = Path(work) / "proton"
            runner.write_text("#!/bin/sh\\n")
            runner.chmod(0o755)
            with (
                patch.object(smoke, "validate_package",
                             return_value=(Path("/fake/amdhip64_7.dll"),
                                           Path("/fake/x86_64-unix/amdhip64_7.so"),
                                           Path("/fake/rocm/lib/libamdhip64.so.7"))),
                patch.object(smoke.shutil, "which", return_value="/usr/bin/winegcc"),
                patch.object(smoke.shutil, "copy2"),
                patch.object(smoke.subprocess, "run") as run,
            ):
                def mock_run(command, **kwargs):
                    result = type("Result", (), {"returncode": 0, "stdout": "", "stderr": ""})()
                    if "winegcc" in command[0]:
                        Path(command[command.index("-o") + 1]).write_bytes(b"MZok")
                    else:
                        (Path(command[2]).parent / "hip7-smoke-pass.txt").write_text(
                            "PASS: Wine PE -> Unix HIP -> GPU 2D round-trip\\n")
                        (Path(command[2]).parent / "hip7-extended-status.txt").write_text(
                            "hipCreateTextureObject: 98\\n")
                    return result
                run.side_effect = mock_run
                report = smoke.smoke(Path(work), proton=runner, extended=True)
                self.assertFalse(report["passed"])
                self.assertFalse(report["gpu_validation_marker"])
                self.assertIn("hipCreateTextureObject", report["extended_status"])

    def test_incompatible_binary_receipt_is_rejected(self):
        with tempfile.TemporaryDirectory() as work:
            package = Path(work)
            (package / "amdnr-linux").mkdir()
            (package / "amdnr-linux/run.sh").write_text("run")
            (package / "d3d12.dll").write_bytes(b"fake")
            with self.assertRaisesRegex(ValueError, "verified"):
                smoke.validate_package(package)


if __name__ == "__main__":
    unittest.main()
