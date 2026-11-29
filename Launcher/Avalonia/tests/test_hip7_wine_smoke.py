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
