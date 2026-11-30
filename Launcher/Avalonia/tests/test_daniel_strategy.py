"""Offline regression tests for automatic Daniel runtime strategy selection."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import daniel_strategy as ds


class StrategyTests(unittest.TestCase):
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

    def test_lmxxf_is_preserved(self):
        self.assertEqual(ds.resolve("lmxxf", ("lmxxf",))[1].kind, "lmxxf")


if __name__ == "__main__":
    unittest.main()
