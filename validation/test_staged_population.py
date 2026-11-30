import json
import subprocess
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from validation import evaluate_staged_population as ev, staged_population as m
from validation import nearby_egress as nearby, unseen_artist as park


class StagedPopulationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.history = m.end_history()
        cls.sessions = park.load_sessions(park.HISTORY)
        cls.dates, cls.parking = nearby.calendar(), park.records(nearby.REFERENCE)

    def test_end_stage_holds_out_artist_alias_tour_alias_and_unavailable_clocks(self):
        start = datetime(2026, 11, 27, 19)
        refs = self.history.iloc[:5].copy()
        refs["가수ID"] = ["조용필", "other1", "other2", "other3", "other4"]
        refs["KOPIS_ID"] = ["", "PF01", "", "", ""]
        refs["행사별칭"] = ["", "", "Pf01", "", ""]
        refs["종료가용일"] = ["2026-11-01"] * 3 + ["2026-11-27", "2026-11-26"]
        anchor, end, days = m.end_forecast(
            refs, "Cho Yong Pil", "pf01", start, None, "", start
        )
        self.assertEqual(days, [refs.index[-1]])
        last = refs.iloc[-1]
        self.assertEqual(end - anchor, timedelta(minutes=last.지연_분))
        with self.assertRaises(ValueError):
            m.end_forecast(refs.iloc[0:0], "X", "X", start, None, "", start)

    def test_separate_half_and_late_width_and_no_held_out_labels(self):
        start = datetime(2026, 11, 27, 19)
        title, end = m.notice(start, "PF301499")

        def forecasts(sessions):
            return m.forecast(
                sessions,
                self.history,
                "조용필",
                "PF301499",
                start,
                end,
                title,
                start,
                self.dates,
                self.parking,
            )

        result, info = forecasts(self.sessions)
        damaged = [
            dict(s, marks=[None] * 10, end=None) if s["artist"] == "조용필" else s
            for s in self.sessions
        ]
        self.assertEqual(forecasts(damaged), (result, info))
        self.assertEqual(result[m.END].end, result[m.COMBINED].end)
        self.assertEqual(result[m.HALF].marks[4], result[m.COMBINED].marks[4])
        self.assertNotEqual(result[m.END].marks[4], result[m.HALF].marks[4])
        self.assertAlmostEqual(
            result[m.END].marks[8] - result[m.END].marks[4],
            result[m.HALF].marks[8] - result[m.HALF].marks[4],
        )
        self.assertEqual(result[m.COMBINED].marks, sorted(result[m.COMBINED].marks))

    def test_replay_clocks_and_shared_observation_bins(self):
        with TemporaryDirectory() as tmp:
            ev.run(Path(tmp))
            rows = park.records(Path(tmp) / "공연별_예측과오차.csv")
            exo = [r for r in rows if r["가수"] == "EXO" and r["방법"] == m.COMBINED]
            self.assertEqual(len(exo), 9)
            self.assertEqual(len({r["예측50_KST"] for r in exo}), 1)
            self.assertEqual(len({r["관측90_KST"] for r in exo}) > 1, True)
            curves = park.records(Path(tmp) / "5분곡선_시계비교.csv")
            for r in rows:
                if r["관측근거"] == "예정기준":
                    self.assertEqual(r["종료절대오차_분"], "")
                if r["종료중심가정"] != "True":
                    continue
                matched = [
                    p
                    for p in curves
                    if all(p[k] == r[k] for k in ("학습구분", "공연일", "방법"))
                ]
                self.assertEqual(len(matched), int(r["관측시점수"]))
                mae = sum(
                    abs(float(p["예측_pct"]) - float(p["관측_pct"])) for p in matched
                ) / len(matched)
                self.assertAlmostEqual(mae, float(r["시계5분곡선_MAE_pctp"]))

    def test_frozen_staged_score_uses_predicted_end_with_missing_notice(self):
        with TemporaryDirectory() as tmp:
            output = Path(tmp) / "future.json"
            subprocess.run(
                [
                    sys.executable,
                    "validation/unseen_artist.py",
                    "predict",
                    "--method",
                    "staged-tail",
                    "--artist",
                    "다른가수",
                    "--tour",
                    "TEST",
                    "--start",
                    "2099-07-12 19:00",
                    "--out",
                    str(output),
                ],
                cwd=park.ROOT,
                check=True,
            )
            frozen = json.loads(output.read_text())
            self.assertIsNone(frozen["예정종료_KST"])
            prediction = park.kst(frozen["예측종료_KST"])
            end = prediction + timedelta(minutes=15)
            obs = [
                (end + timedelta(minutes=i * 5), 100 - i, 100 - i, 100 - i)
                for i in range(-1, 20)
            ]
            rows = park.score(frozen, obs, end)
            for r in rows:
                self.assertAlmostEqual(
                    r["시계시각오차_분"] - r["종료후경과오차_분"], -15, delta=0.02
                )
            marks = [r["종료후_분"] for r in frozen["분위별예측"]]
            self.assertAlmostEqual(
                rows[0]["시계기준_5분곡선_MAE_pctp"],
                park.curve_mae(marks, park.observed_profile(obs, end)[1], 15),
            )
