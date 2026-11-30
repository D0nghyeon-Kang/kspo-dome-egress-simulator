import unittest
from datetime import datetime, timedelta

from validation import tour_population_curve as tour, compare_population as cp


class TourPopulationTest(unittest.TestCase):
    def test_pooled_intervals_remove_reversals_without_shifting_other_bins(self):
        observed = [0, 0.4, 0.6, 0.1, 0.1, 0.9, 1]
        result = tour.monotone(observed)
        for got, want in zip(result, [0, 0.3, 0.3, 0.3, 0.3, 0.9, 1]):
            self.assertAlmostEqual(got, want)
        self.assertAlmostEqual(sum(result), sum(observed))

    def test_fit_excludes_other_tours_and_unavailable_observations(self):
        at = datetime(2026, 11, 28, 17, 19)
        prior = {
            "origin": at - timedelta(days=1),
            "available": at - timedelta(hours=15),
            "tour": "A",
            "curve": [(m, m / 90) for m in tour.GRID],
        }
        future = {
            **prior,
            "origin": at - timedelta(hours=1),
            "available": at + timedelta(hours=2),
            "curve": [(m, 1) for m in tour.GRID],
        }
        self.assertEqual(
            tour.fit(
                [prior, future, {**future, "tour": "B", "available": at}], "A", at
            ),
            prior["curve"],
        )
        with self.assertRaises(ValueError):
            tour.fit([future], "A", at)

    def test_complete_29th_outcome_scores_the_three_frozen_curves_and_missing_stays_blank(
        self,
    ):
        record = tour.tail.load(tour.FILE)
        models = record["예측"]
        origin = datetime.fromisoformat(record["공식예정종료_KST"])
        pending = tour.compare(models, origin, None)
        self.assertTrue(
            all(
                row["90_절대오차_분"] is None and row["곡선_MAE_%p"] is None
                for row in pending
            )
        )
        curve = models[tour.TOUR]["곡선"]
        obs = {
            "drop": 100,
            "curve": [(m, f, 100 * (1 - f)) for m, f in curve],
            "crossings": {level: cp.time_to(curve, level / 100) for level in (50, 90)},
        }
        scored = {r["방법"]: r for r in tour.compare(models, origin, obs)}
        self.assertEqual(scored[tour.TOUR]["90_절대오차_분"], 0)
        self.assertEqual(scored[tour.TOUR]["곡선_MAE_%p"], 0)
        self.assertGreater(scored[tour.LATE]["90_절대오차_분"], 0)
        self.assertEqual(len({r["관측90_KST"] for r in scored.values()}), 1)
        self.assertEqual(
            {r["회차"] for r in record["학습"]}, {"1127_조용필", "1128_조용필"}
        )
