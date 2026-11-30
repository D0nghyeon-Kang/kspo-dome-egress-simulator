import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from validation import cho_population_tail as tail, compare_population as cp, run_show


class TailTest(unittest.TestCase):
    def test_curve_retains_first_half_and_hits_frozen_crossings(self):
        record = tail.load(tail.FILE)
        original = tail.uniform(tail.load(tail.PRED / f"{tail.SHOW}.json"))
        duration = (32.46875 + 31.3125) / 2
        factor, curve = tail.stretch(original, duration)
        self.assertAlmostEqual(factor, duration / 15.2)
        self.assertEqual(curve, record["후반보정_누적곡선_경과분_비율"])
        self.assertAlmostEqual(cp.time_to(curve, 0.5), 25.5)
        self.assertAlmostEqual(cp.time_to(curve, 0.9), 25.5 + duration)
        for m in range(26):
            self.assertEqual(
                cp.model_frac_at(curve, m), original["곡선_분별_누적비율"][m]
            )

    def test_two_forecasts_and_two_anchors_share_one_observation(self):
        record = tail.load(tail.FILE)
        origin = datetime(2026, 11, 29, 19, 10)
        self.assertTrue(
            all(
                r["절대오차감소_분"] is None for r in tail.compare(record, None, origin)
            )
        )
        for minutes in (40.7, record["보정90%_분"], (40.7 + record["보정90%_분"]) / 2):
            a, b = tail.compare(record, {"crossings": {90: minutes}}, origin)
            self.assertEqual(a["공원관측90%_KST"], b["공원관측90%_KST"])
            self.assertEqual(
                a["더가까운예측"],
                "기존"
                if minutes == 40.7
                else ("후반 보정" if minutes == record["보정90%_분"] else "동률"),
            )
            self.assertAlmostEqual(
                b["기존_예측빼기관측_분"] - a["기존_예측빼기관측_분"], 15
            )
            self.assertAlmostEqual(
                b["후반보정_예측빼기관측_분"] - a["후반보정_예측빼기관측_분"], 15
            )

    def test_freeze_is_create_only(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "pred.json"
            run_show.save_prediction(path, {"n": 1}, per_show=True)
            with self.assertRaises(FileExistsError):
                run_show.save_prediction(path, {"n": 2}, per_show=True)
            self.assertEqual(tail.load(path), {"n": 1})
