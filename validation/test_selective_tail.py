import unittest
from datetime import datetime, timedelta
from tempfile import TemporaryDirectory
from pathlib import Path

from validation import archive_tail as archive, evaluate_selective_tail as ev
from validation import nearby_egress as nearby, unseen_artist as park


class SelectiveTailTests(unittest.TestCase):
    def test_decision_at_grid_edges_and_without_reference(self):
        marks = [5 * i for i in range(1, 11)]  # 50→90% = 20 min
        self.assertFalse(archive.decision(marks, [])["보정선택"])
        for prior, use in [(15.0, True), (15.01, False), (24.99, False), (25.0, True)]:
            with self.subTest(prior=prior):
                labels = [{"가수": "A", "공연일": "2026-10-01", "후반폭_분": prior}]
                self.assertEqual(archive.decision(marks, labels)["보정선택"], use)
                revised, _ = archive.apply(marks, [(m, m) for m in marks], labels, 1)
                self.assertEqual(marks[:5], revised[:5])
                self.assertAlmostEqual(revised[8] - revised[4], (20 + prior) / 2)

    def test_missing_plan_only_supports_shape_when_target_offsets_are_empty(self):
        sessions = park.load_sessions(park.HISTORY)
        dates, parking = nearby.calendar(), park.records(nearby.REFERENCE)
        for name, tour, start in [
            ("ROY KIM", "PF301234", datetime(2026, 11, 21, 18)),
            ("엑소", "PF299607", datetime(2026, 11, 8, 17)),
        ]:

            def forecast(planned):
                return ev.forecast(
                    sessions, name, tour, start, planned, dates, parking, None
                )

            elapsed, a = forecast(None)
            shifted, b = forecast(start + timedelta(hours=4))
            self.assertEqual(a, b)
            self.assertEqual(elapsed["보정선택"], shifted["보정선택"])
            self.assertNotIn(start.date().isoformat(), elapsed["보조후보_공연일"])
            self.assertEqual(
                a["선택보정"], a["항상보정"] if elapsed["보정선택"] else a["기존"]
            )
            self.assertEqual(a["기존"][:5], a["선택보정"][:5])
        with self.assertRaises(ValueError):
            ev.forecast(
                sessions,
                "조용필",
                "PF301499",
                datetime(2026, 11, 27, 19),
                None,
                dates,
                parking,
                None,
            )

    def test_replay_does_not_select_on_target_outcomes(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            ev.run(out)
            rows = park.records(out / "회차별_오차와_선택근거.csv")
            exo = [r for r in rows if r["가수"] == "EXO" and r["방법"] == "선택보정"]
            self.assertGreater(len({r["관측기준_KST"] for r in exo}), 1)
            for field in ("예측50_분", "예측90_분", "보정선택"):
                self.assertEqual(len({r[field] for r in exo}), 1)
            for row in rows:
                self.assertAlmostEqual(
                    float(row["90_부호오차_분"]),
                    float(row["50_부호오차_분"]) + float(row["후반폭_부호오차_분"]),
                )
            self.assertTrue(
                all(
                    r["가수"] == "조용필"
                    for r in rows
                    if r["검증"].startswith("시간순")
                )
            )
            coverage = park.records(out / "시간순검증_가능여부.csv")
            self.assertEqual(sum(r["시간순_시계검증"] == "True" for r in coverage), 3)
            forward = next(r for r in rows if r["검증"] == ev.FORWARD)
            self.assertEqual(forward["예정종료_KST"], "2026-11-27 21:10:00")
            self.assertEqual(forward["관측기준_KST"], "2026-11-27 21:25:00")
