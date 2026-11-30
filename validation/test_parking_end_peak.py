import unittest

import pandas as pd

from validation.parking_end_peak import decompose, first_peak


class EndPeakTest(unittest.TestCase):
    def test_midnight_and_tied_maximum(self):
        scheduled = pd.Timestamp("2025-12-25 23:50")
        actual = pd.Timestamp("2025-12-26 00:05")
        peak, _ = first_peak(scheduled, [1, 2, 3, 8, 8, 1, 8])
        self.assertEqual(peak, actual)
        row = decompose(scheduled, actual, peak, actual + pd.Timedelta(minutes=10), peak)
        self.assertEqual(row["관측_확인종료후간격_분"], 0)
        self.assertEqual(row["시각이동만_피크오차_분"], 15)
        self.assertEqual(row["절대오차감소_분"], -10)

    def test_scheduled_window_can_peak_before_actual_end(self):
        base = pd.Timestamp("2025-02-14 22:00")
        def at(minute):
            return base + pd.Timedelta(minutes=minute)
        row = decompose(base, at(30), at(80), at(110), at(20))
        self.assertEqual(row["관측_확인종료후간격_분"], -10)
        self.assertEqual(row["기존피크오차_분"], 60)
        self.assertEqual(row["재계산_피크오차_분"], 90)

    def test_no_positive_peak_is_unknown(self):
        with self.assertRaises(ValueError):
            first_peak(pd.Timestamp("2025-04-20"), [0, 0])
