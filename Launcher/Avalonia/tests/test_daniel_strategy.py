"""Offline regression tests for automatic Daniel runtime strategy selection."""
from pathlib import Path
import sys
import unittest
import json
import subprocess

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import daniel_strategy as ds
import community_bridge as bridge


class StrategyTests(unittest.TestCase):
    def test_installation_family_boundary(self):
        for version in ("0.4.0", "0.5.1", "0.6", "0.6.0", "0.6.0.0"):
            with self.subTest(version=version):
                self.assertEqual(ds.installation_strategy(version), ds.LEGACY)
        for version in ("0.6.0.1", "0.6.1", "0.7.0", "0.8.0", "0.9.0", "0.10.0", "1.0.0", "2.0.0"):
            with self.subTest(version=version):
                self.assertEqual(ds.installation_strategy(version), ds.NEURALHUB)

    def test_legacy_api_cannot_admit_newer_version_even_if_listed(self):
        for version in ("0.6.1", "0.7.0", "0.9.0", "1.0.0"):
            with self.subTest(version=version):
                with self.assertRaises(ds.RuntimeUnavailable):
                    ds.resolve(version, ("0.6.0", version))
                self.assertEqual(ds.resolve("latest", ("0.6.0", version))[0], "0.6.0")

    def test_latest_chooses_newest_verified_not_upstream(self):
        self.assertEqual(ds.resolve("latest", ("lmxxf", "0.4.3", "0.6.0"))[0], "0.6.0")

    def test_latest_no_daniel_fails(self):
        with self.assertRaises(ds.RuntimeUnavailable):
            ds.resolve("latest", ("lmxxf",))

    def test_legacy_unchanged(self):
        version, strategy = ds.resolve("0.5.1", ("lmxxf", "0.5.1"))
        self.assertEqual((version, strategy.kind), ("0.5.1", "legacy-pass-dll"))

    def test_neuralhub_09_fails_closed(self):
        with self.assertRaisesRegex(ds.RuntimeUnavailable, "NeuralHub"):
            ds.resolve("0.9.0", ("lmxxf", "0.6.0"))

    def test_neuralhub_08_fails_closed(self):
        with self.assertRaises(ds.RuntimeUnavailable):
            ds.resolve("0.8.0", ("lmxxf", "0.6.0"))

    def test_unknown_does_not_fallback(self):
        with self.assertRaises(ds.RuntimeUnavailable):
            ds.resolve("0.7.7", ("lmxxf", "0.6.0"))

    def test_invalid_is_not_accepted(self):
        with self.assertRaises(ds.RuntimeUnavailable):
            ds.resolve("../0.6.0", ("0.6.0",))

    def test_launcher_resolves_latest_before_staging(self):
        host, selected = bridge.validate_pair(bridge.DEFAULT_HOST_VERSION, "latest")
        self.assertEqual(host, bridge.DEFAULT_HOST_VERSION)
        self.assertEqual(selected, "0.6.0")

    def test_launcher_catalog_offers_latest(self):
        self.assertIn("latest", bridge.compatible_runtimes(bridge.DEFAULT_HOST_VERSION))

    def test_launcher_rejects_neuralhub_without_strategy(self):
        with self.assertRaises(ds.RuntimeUnavailable):
            bridge.validate_pair(bridge.DEFAULT_HOST_VERSION, "0.9.0")

    def test_cli_accepts_latest_and_resolves_to_existing_verified_runtime(self):
        launcher = Path(__file__).resolve().parents[1] / "amdnr_launcher.py"
        run = subprocess.run(
            [sys.executable, str(launcher), "--bridge-status-json",
             "--bridge-runtime", "latest",
             "--bridge-host-version", "0.3.4.2"],
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(run.returncode, 0, run.stderr or run.stdout)
        result = json.loads(run.stdout)
        self.assertEqual(result["selected_runtime"], "0.5.0")

    def test_lmxxf_is_preserved(self):
        self.assertEqual(ds.resolve("lmxxf", ("lmxxf",))[1].kind, "lmxxf")


if __name__ == "__main__":
    unittest.main()
