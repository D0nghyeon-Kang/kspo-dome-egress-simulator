import json
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory

import pandas as pd

from validation import evaluate_adaptive_end as ev, staged_population as m
from validation import nearby_egress as nearby, unseen_artist as park


class AdaptiveEndTests(unittest.TestCase):
    def test_asymmetric_loss_tie_and_fallback(self):
        start = datetime(2026, 11, 27, 19)
        planned = start + timedelta(hours=2)

        def select(delays):
            refs = pd.DataFrame(
                {
                    "지연_분": delays,
                    "러닝타임": [120] * len(delays),
                    "가수ID": [str(i) for i in range(len(delays))],
                }
            )
            return m.select_delay(
                refs, start, planned, planned + timedelta(minutes=30), "", 20, [(20, 1)]
            )

        _, info = select([10, 10, 30, 30, 30])
        self.assertEqual(info["선택보정_분"], 10)
        self.assertAlmostEqual(info["후보별50비용"][2]["가중비용_분"], 12)
        self.assertEqual(select([0, 30, 30])[0], planned)
        self.assertEqual(select([])[0], planned)
        end, missing = m.select_delay(
            pd.DataFrame(), start, None, planned, "", 20, [(20, 1)]
        )
        self.assertEqual(end, planned)
        self.assertIsNone(missing["선택보정_분"])

    def test_prediction_ignores_target_and_late_records_and_recomputes_shape(self):
        start = datetime(2026, 11, 27, 19)
        cutoff = start - timedelta(seconds=1)
        title, planned = m.notice(start, "PF301499")
        h, sessions = m.end_history(), park.load_sessions(park.HISTORY)

        def forecast(history, donors, as_of=cutoff):
            return m.forecast(
                donors,
                history,
                "Cho Yong Pil",
                "pf301499",
                start,
                planned,
                title,
                as_of,
                nearby.calendar(),
                park.records(nearby.REFERENCE),
                choose_delay=True,
            )

        dates = ["2024-07-01", "2024-07-02", "2024-07-03"]
        extra = h.iloc[:3].copy()
        extra.index = dates
        extra["가수ID"] = ["조용필", "다른가수", "미래"]
        extra["행사별칭"] = ["a", "PF301499", "b"]
        extra["종료가용일"] = ["2024-08-01", "2024-08-01", "2026-11-28"]
        extra["지연_분"] = 9999
        corrupted = [
            dict(s, marks=[999.0] * 10) if s["artist"] == "조용필" else s
            for s in sessions
        ]
        predictions, info = forecast(h, sessions)
        self.assertEqual(
            forecast(pd.concat([h, extra]), corrupted), (predictions, info)
        )
        self.assertEqual(
            predictions[m.ADAPTIVE].marks[4], predictions[m.COMBINED].marks[4]
        )
        self.assertNotEqual(
            predictions[m.ADAPTIVE].marks[8], predictions[m.COMBINED].marks[8]
        )
        with self.assertRaises(ValueError):
            forecast(h, sessions, None)

    def test_replay_scores_use_same_clock_and_observed_bins(self):
        with TemporaryDirectory() as tmp:
            ev.run(Path(tmp))
            scores = park.records(Path(tmp) / "회차별_예측과오차.csv")
            curves = park.records(Path(tmp) / "5분곡선.csv")
            coverage = park.records(Path(tmp) / "채점가능회차.csv")
            self.assertEqual(sum(r["채점가능"] == "True" for r in coverage), 3)
            for r in scores:
                if r["관측근거"] == "예정기준":
                    self.assertEqual(r["종료절대오차_분"], "")
                matched = [
                    p
                    for p in curves
                    if (p["공연일"], p["모델"]) == (r["공연일"], r["모델"])
                ]
                self.assertEqual(len(matched), int(r["관측시점수"]))
                self.assertAlmostEqual(
                    mean(
                        abs(float(p["관측_pct"]) - float(p["예측_pct"]))
                        for p in matched
                    ),
                    float(r["시계5분곡선_MAE_pctp"]),
                )
                for q in (50, 90):
                    clock_error = (
                        park.kst(r[f"예측{q}_KST"]) - park.kst(r[f"관측{q}_KST"])
                    ).total_seconds() / 60
                    self.assertAlmostEqual(clock_error, float(r[f"시계{q}부호오차_분"]))

    def test_frozen_forecast_can_be_rebuilt_at_original_cutoff(self):
        folder = park.ROOT / "validation/predictions"
        frozen = json.loads((folder / "1204_이승철.adaptive-end.json").read_text())
        older = json.loads((folder / "1204_이승철.staged-tail.json").read_text())
        predictions, info = m.forecast(
            park.load_sessions(park.HISTORY),
            m.end_history(),
            frozen["가수"],
            frozen["투어"],
            park.kst(frozen["예정시작_KST"]),
            park.kst(frozen["예정종료_KST"]),
            frozen["보정근거"]["공연명"],
            park.kst(frozen["생성_KST"]),
            nearby.calendar(),
            park.records(nearby.REFERENCE),
            choose_delay=True,
        )
        self.assertEqual(frozen["보정근거"], info)
        self.assertEqual(
            frozen["예측종료_KST"], predictions[m.ADAPTIVE].end.isoformat()
        )
        self.assertEqual(
            [r["종료후_분"] for r in older["분위별예측"]], predictions[m.COMBINED].marks
        )
