from __future__ import annotations

import unittest

import reliability_stats


class SharedWilsonModuleTests(unittest.TestCase):
    def test_canonical_m1c_interval_is_unchanged(self) -> None:
        # README / evidence: 2 failures in 20 valid trials -> 2.8%-30.1%.
        low, high = reliability_stats.wilson_interval(2, 20)
        self.assertEqual(round(low, 3), 0.028)
        self.assertEqual(round(high, 3), 0.301)

    def test_zero_of_twenty_has_nonzero_upper_bound(self) -> None:
        low, high = reliability_stats.wilson_interval(0, 20)
        self.assertEqual(low, 0.0)
        self.assertGreater(high, 0.0)


if __name__ == "__main__":
    unittest.main()
