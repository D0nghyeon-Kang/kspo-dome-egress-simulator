import unittest

import pandas as pd

from validation import two_stage_parking_peak as m


class TwoStagePeakTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.truth, cls.targets, cls.history = m.load_data()

    def test_same_artist_tour_alias_and_late_records_are_excluded_independently(self):
        target = self.targets.loc["2025-02-14"]
        history = self.history.loc[["2023-04-01"] * 5].copy()
        history.index = [f"2024-01-0{i}" for i in range(1, 6)]
        history["가수ID"] = [target.가수ID, "b", "c", "d", "e"]
        history["투어ID"] = ["a", target.행사별칭, "c", "d", "e"]
        history["행사별칭"] = ["a", "b", target.투어ID, "d", "e"]
        history["종료가용일"] = ["2024-01-20"] * 5
        history["간격가용일"] = ["2024-01-20"] * 4 + ["2026-01-01"]
        self.assertEqual(
            list(m.training_rows(history, target, "종료", "2025-02-14").index),
            list(history.index[3:]),
        )
        self.assertEqual(
            list(m.training_rows(history, target, "간격", "2025-02-14").index),
            [history.index[3]],
        )

    def test_all_folds_have_disjoint_training_and_correct_error_decomposition(self):
        out = m.evaluate(self.truth, self.targets, self.history)
        self.assertEqual(len(out), 24)
        for _, row in out.iterrows():
            day = row["공연일"]
            target = self.targets.loc[day]
            for stage in ["종료", "간격"]:
                dates = (
                    row[stage + "학습일"].split("|") if row[stage + "학습일"] else []
                )
                used = self.history.loc[dates]
                self.assertFalse(used.가수ID.eq(target.가수ID).any())
                self.assertTrue(
                    {*used.투어ID, *used.행사별칭}.isdisjoint(
                        {target.투어ID, target.행사별칭}
                    )
                )
                if row["검증"] == m.PAST:
                    self.assertTrue(all(d < day for d in dates))
                    self.assertTrue(used[stage + "가용일"].le(day).all())
                else:
                    self.assertGreater(len(used), 0)
            self.assertEqual(
                row["종료오차_분"] + row["간격오차_분"], row["두 단계 학습_오차분"]
            )

    def test_public_entry_matches_replay_and_handles_empty_lag_history(self):
        day = "2025-02-14"
        show = dict(
            공연일=day,
            가수ID="윤하",
            투어ID="PF257188",
            공연명="윤하 앵콜 콘서트",
            시작_KST="20:00",
            러닝타임=120,
            주변행사수=2,
        )
        pred = m.predict_show(show, self.history, day)
        stored = m.predict(
            self.history, self.targets.loc[day], pd.Timestamp(day + " 22:00"), day
        )
        self.assertEqual(pred, stored)
        self.assertEqual(
            (pred["종료학습수"], pred["간격학습수"], pred["예측간격_분"]), (2, 0, 20)
        )
        old = m.predict_show(show, self.history, "2022-01-01")
        self.assertEqual(old["예측지연_분"], 0)
        self.assertEqual(old["두단계피크_KST"], pd.Timestamp(day + " 22:20"))
        # Outcome fields supplied by a caller cannot become features.
        show.update(실제종료_KST="2099-12-31 19:00", 실측피크_KST="2100-01-01 00:00")
        self.assertEqual(m.predict_show(show, self.history, day), pred)
