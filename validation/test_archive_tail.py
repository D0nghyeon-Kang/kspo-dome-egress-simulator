import unittest
from datetime import datetime, timedelta

try:
    from . import archive_tail as a
except ImportError:
    import archive_tail as a


class ArchiveTailTests(unittest.TestCase):
    def test_group_exclusions_and_cutoff(self):
        self.assertFalse(
            a.archive_labels(cutoff=a.SOURCE_CUTOFF - timedelta(seconds=1))
        )
        selected = a.archive_labels("투모로우바이투게더", "pf299607", a.SOURCE_CUTOFF)
        self.assertEqual({row["가수"] for row in selected}, {"WOODZ"})

    def test_training_interpolation_needs_both_neighbors(self):
        anchor = datetime(2026, 10, 31, 20, 30)
        raw = {anchor + i * a.FIVE: (100 - i, 105 - i) for i in range(-1, 20)}
        del raw[anchor + a.FIVE]
        self.assertEqual(a.grid_width(raw, anchor)[1], 20)
        del raw[anchor + 2 * a.FIVE]
        with self.assertRaises(ValueError):
            a.grid_width(raw, anchor)

    def test_median_and_past_half_preserved(self):
        labels = a.archive_labels()
        self.assertEqual(len({r["공연일"] for r in labels}), 3)
        marks = [float(i * 5) for i in range(1, 11)]
        bounds = [(m - 1, m + 1) for m in marks]
        revised, spread = a.apply(marks, bounds, labels, 1)
        self.assertEqual(revised[:5], marks[:5])
        self.assertEqual(revised, sorted(revised))
        self.assertAlmostEqual(
            revised[8] - revised[4], (20 + a.reference_width(labels)) / 2
        )
        self.assertTrue(all(lo <= m <= hi for m, (lo, hi) in zip(revised, spread)))


if __name__ == "__main__":
    unittest.main()
