import unittest
from dataclasses import replace
from datetime import date, datetime
from unittest.mock import patch

import numpy as np

from validation import compare_parking_curves as model, parking_event_bins as eb


class ParkingCurvesTest(unittest.TestCase):
    def case(self, day, tour, n):
        day = date.fromisoformat(day)
        e = eb.CalendarDay(
            day, tour, tour, "18:00", "18:00", "20:00", 1, 9000, "", "KOPIS"
        )
        return model.Case(e, eb.at(day, "20:00"), 200, 100, np.ones(36), np.full(36, n))

    def test_exclude_entire_tour_and_one_neighbor_per_other_tour(self):
        target = self.case("2025-07-19", "target", 200)
        pool = [
            self.case("2025-07-12", "target", 999),
            self.case("2025-03-01", "A", 12),
            self.case("2025-03-02", "A", 80),
            self.case("2025-03-08", "B", 4),
        ]
        forecast, selected = model.analog(target, pool)
        self.assertEqual([c.event.tour for c in selected], ["A", "B"])
        np.testing.assert_array_equal(forecast, np.full(36, 8))
        # Changing the outcome on the held-out day may only affect its score.
        np.testing.assert_array_equal(
            forecast, model.analog(replace(target, observed=np.zeros(36)), pool)[0]
        )

    def test_peak_ties_and_total_vs_bin_error(self):
        c = self.case("2025-01-10", "A", 0)
        c.observed[[2, 3]] = 10
        pred = np.zeros(36)
        pred[[1, 3]] = [10, 10 - 1e-8]
        scores = model.score(c, pred)
        self.assertEqual(scores["첫피크절대오차_분"], 5)
        self.assertEqual(scores["공동피크최소시차_분"], 0)
        self.assertAlmostEqual(scores["5분출차_MAE_대"], 20 / 36)
        self.assertAlmostEqual(scores["3시간총량절대오차_대"], 0)

    def test_hybrid_preserves_all_peak_bins_and_analog_mass(self):
        fixed = np.zeros(36)
        fixed[[14, 15, 20]] = 12
        fixed[16] = 5
        similar = np.full(36, 23.25)
        for background in [0, 10]:
            shape = fixed + background
            combined = model.scale_to_total(shape, similar.sum())
            self.assertEqual(model.peaks(combined), [[70, 80], [100, 105]])
            self.assertAlmostEqual(combined.sum(), similar.sum())
            self.assertEqual(combined[0] > 0, background > 0)
            np.testing.assert_allclose(combined / combined.sum(), shape / shape.sum())

    def test_scale_zero_and_missing_peak(self):
        np.testing.assert_array_equal(model.scale_to_total([2, 3], 0), [0, 0])
        with self.assertRaises(ValueError):
            model.scale_to_total([0, 0], 5)

    def test_compare_uses_heldout_analog_total_and_peak_from_shifted_curve(self):
        train = self.case("2025-03-01", "train", 12)
        test = self.case("2025-07-11", "test", 200)
        fixed = [0] * 14 + [10, 10, 0, 10] + [0] * 18
        replay = [{"60분보정": {"5분_출차대수": fixed}}] * 2
        with patch.object(model.pf, "replay", return_value=replay):
            scores, bins = model.compare(
                [train, test], [c.event for c in [train, test]]
            )
        methods = {r["방법"]: r for r in scores if r["검증"] == model.FORWARD}
        series = [r for r in bins if r["검증"] == model.FORWARD]
        self.assertEqual(len(series), 36)
        for key in (model.HYBRID, model.HYBRID_PARK):
            self.assertEqual(methods[key]["학습후보투어"], "train")
            self.assertEqual(
                methods[key]["예측피크_KST"], methods[model.RAW]["예측피크_KST"]
            )
            self.assertAlmostEqual(sum(r[key] for r in series), 36 * 12)
            self.assertAlmostEqual(
                methods[key]["예측3시간_대"], methods[model.SIMILAR]["예측3시간_대"]
            )
        self.assertGreater(series[0][model.HYBRID_PARK], series[0][model.HYBRID])

    def test_midnight_and_partial_source(self):
        data = {s: np.zeros((2, eb.SIZE), dtype=int) for s in eb.NAMES}
        jan1 = datetime(2025, 1, 1, 23, 55)
        pos = eb.slot(jan1)
        data["monthly"][0, pos] = 4
        data["monthly"][1, pos : pos + 2] = [4, 1]
        p = eb.Parking(data)
        self.assertIsNone(p.window("monthly", jan1, 2, 1))
        self.assertEqual(p.status("monthly", 1), "부분")
        self.assertEqual(p.status("monthly", 2), "미확인")
        data["monthly"][0, pos + 1] = 1
        np.testing.assert_array_equal(
            eb.Parking(data).window("monthly", jan1, 2, 1), [4, 1]
        )
