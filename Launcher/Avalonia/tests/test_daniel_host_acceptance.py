"""Real Daniel host acceptance: fail-closed witness and actual pipeline invocation."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import daniel_host_acceptance as target


class DanielHostAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.work = self.root / "work"
        self.work.mkdir()

    def _report(self, *, status="passed", daniel="passed", change=True):
        self.work.joinpath("results.json").write_text(json.dumps({
            "status": status, "tests": [
                {"log": "host-pipeline-baseline.log", "status": "passed", "exit_code": 0},
                {"log": "host-pipeline-daniel.log", "status": daniel, "exit_code": 0},
            ]}))
        for label in ("baseline", "daniel"):
            self.work.joinpath(f"host-pipeline-{label}.log").write_text("PASS: real host\n")
        from array import array
        self.work.joinpath("host-baseline.bin").write_bytes(array("f", [0.1] * 100).tobytes())
        value = 0.2 if change else 0.1
        self.work.joinpath("host-daniel.bin").write_bytes(array("f", [value] * 100).tobytes())

    def test_requires_real_host_pipeline_and_changed_pixels(self):
        self._report()
        result = target.validate_report(self.work)
        self.assertTrue(result["passed"])
        self.assertTrue(result["material_change"])
        self.assertFalse(result["gameplay_verified"])
        self.assertGreater(result["mean_absolute_change"], 0.05)

    def test_missing_skipped_or_failed_pipeline_never_passes(self):
        for state in ("skipped", "failed"):
            with self.subTest(state=state):
                self._report(daniel=state)
                with self.assertRaisesRegex(ValueError, "missing, skipped or failed"):
                    target.validate_report(self.work)
        self._report(status="failed")
        with self.assertRaisesRegex(ValueError, "did not pass"):
            target.validate_report(self.work)
        self._report()
        (self.work / "host-pipeline-daniel.log").unlink()
        with self.assertRaisesRegex(ValueError, "PASS evidence"):
            target.validate_report(self.work)

    def test_equal_or_nonfinite_output_fails(self):
        self._report(change=False)
        with self.assertRaisesRegex(ValueError, "not materially different"):
            target.validate_report(self.work)
        self._report()
        from array import array
        (self.work / "host-daniel.bin").write_bytes(array("f", [float("nan")] * 100).tobytes())
        with self.assertRaisesRegex(ValueError, "non-finite"):
            target.validate_report(self.work)

    def test_missing_prepared_package_never_runs_compilers(self):
        with (patch.object(target.bridge, "validate_pair", return_value=("0.3.5.8.29", "0.6.0")),
              patch.object(target.bridge, "prepared_path", return_value=self.root / "missing"),
              patch.object(target.bridge, "package_is_ready", return_value=False),
              patch.object(target.subprocess, "run") as process):
            with self.assertRaisesRegex(ValueError, "No verified Daniel package"):
                target.acceptance(self.root / "proton")
            process.assert_not_called()

    def test_real_upstream_command_uses_selected_gpu_and_private_workspace(self):
        pkg = self.root / "package"
        pkg.mkdir()
        for name in target._DANIEL:
            (pkg / name).write_bytes(b"fixture")
        src = self.root / "source"
        (src / "linux/tests").mkdir(parents=True)
        (src / "linux/tests/compute.hip").write_text("test")
        (src / "RELEASE-MANIFEST.json").write_text('{"release":"linux-v0.3.7"}')
        (src / "linux/test.py").write_text(
            "# original suite\\n" + target._LMXXF_SWITCH + "\\n")
        (src / "linux/build-tests.sh").write_text(
            "#!/bin/bash\nhipcc --offload-arch=gfx1201 registered.hip\n"
            "hipcc --offload-arch=gfx1201 registered.hip\n")
        proton = self.root / "Proton"
        (proton / "files/bin").mkdir(parents=True)
        (proton / "files/bin/wine").write_text("wine")
        (proton / "proton").write_text("proton")
        (proton / "proton").chmod(0o755)
        commands = []

        def run(cmd, **kwargs):
            commands.append((cmd, kwargs))
            if cmd[0] == sys.executable:
                self.assertEqual(
                    Path(cmd[1]).read_text().count("args.lmxxf = False"), 1)
                self.assertIn(str(src / "linux"), kwargs["env"]["PYTHONPATH"])
                work = Path(cmd[cmd.index("--output") + 1])
                self.assertEqual(cmd[cmd.index("--frames") + 1], "720")
                self.assertIn("--host-pipeline", cmd)
                self.assertEqual(cmd[cmd.index("--daniel-runtime") + 1], str(pkg))
                from array import array
                work.joinpath("results.json").write_text(json.dumps({
                    "status": "passed", "tests": [
                        {"log": name, "status": "passed", "exit_code": 0}
                        for name in target._REQUIRED]}))
                for name in target._REQUIRED:
                    work.joinpath(name).write_text("PASS: host pipeline\n")
                work.joinpath("host-baseline.bin").write_bytes(array("f", [0.1] * 100).tobytes())
                work.joinpath("host-daniel.bin").write_bytes(array("f", [0.2] * 100).tobytes())
            else:
                script = Path(cmd[1]).read_text()
                self.assertNotIn("--offload-arch=gfx1201", script)
                self.assertEqual(script.count("--offload-arch=gfx1030"), 2)
                self.assertIn("AMDNR_BUILD_DIR", kwargs["env"])
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with (patch.object(target.bridge, "validate_pair", return_value=("0.3.5.8.29", "0.6.0")),
              patch.object(target.bridge, "prepared_path", return_value=pkg),
              patch.object(target.bridge, "package_is_ready", return_value=True),
              patch.object(target.bridge, "source_path", return_value=src),
              patch.object(target.bridge, "VERSION", "0.3.7"),
              patch.object(target, "select_local_gpu", return_value={
                  "arch": "gfx1030", "pci": "0000:03:00.0"}),
              patch.object(target.subprocess, "run", side_effect=run)):
            result = target.acceptance(proton, output_root=self.root / "results")
        self.assertEqual(len(commands), 2)
        self.assertTrue(result["passed"])
        self.assertTrue(result["temporary_prefix"])
        self.assertFalse(result["game_files_modified"])
        self.assertEqual(result["gpu_arch"], "gfx1030")


if __name__ == "__main__":
    unittest.main()
