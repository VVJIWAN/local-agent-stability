import unittest

from stats_utils import moving_average, safe_ratio


class TestStatsUtils(unittest.TestCase):
    def test_moving_average_basic(self):
        self.assertEqual(moving_average([1, 2, 3, 4], 2), [1.5, 2.5, 3.5])

    def test_moving_average_full_window(self):
        self.assertEqual(moving_average([2, 4, 6], 3), [4.0])

    def test_moving_average_shorter_than_window(self):
        self.assertEqual(moving_average([1, 2], 5), [])

    def test_moving_average_invalid_window(self):
        with self.assertRaises(ValueError):
            moving_average([1, 2, 3], 0)

    def test_safe_ratio_normal(self):
        self.assertAlmostEqual(safe_ratio(10, 4), 2.5)

    def test_safe_ratio_zero_denominator_default_none(self):
        self.assertIsNone(safe_ratio(10, 0))

    def test_safe_ratio_zero_denominator_custom_default(self):
        self.assertEqual(safe_ratio(10, 0, default=-1.0), -1.0)


if __name__ == "__main__":
    unittest.main()
