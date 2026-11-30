import unittest

import numpy as np
import pandas as pd

from validation import parking_occasion as m


class ParkingOccasionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scores, cls.targets, cls.old, cls.history, cls.notices = m.load()
        cls.rows = m.evaluate(cls.scores, cls.targets, cls.old, cls.history)

    def test_notice_and_final_run_are_distinct(self):
        for day, last, finale in [
            ("2025-04-26", 0, 0),
            ("2025-04-27", 1, 1),
            ("2025-10-24", 0, 0),
            ("2025-02-16", 1, 0),
            ("2025-12-27", 0, 0),
        ]:
            row = self.targets.loc[day]
            self.assertEqual(
                (row.서울연속공연마지막, row.투어최종회차공지), (last, finale)
            )
        start = pd.Timestamp("2025-10-20 18:00")
        self.assertFalse(
            m.occasion("World Tour: Final Edition", start, start, start)[
                "투어최종회차공지"
            ]
        )
        self.assertFalse(m.occasion("World Tour Finale", start)["투어최종회차공지"])
        self.assertFalse(
            m.occasion("15주년 공연", start, start, start)["서울연속공연마지막"]
        )

    def test_lower_bound_only_penalizes_underprediction(self):
        bound = self.history.loc[["2022-09-03"]]
        np.testing.assert_allclose(m.fit_offsets(bound, 100), 0)
        self.assertAlmostEqual(m.fit_offsets(bound, 30)[m.FLAGS.index("기념공지")], 30)
        self.assertTrue((m.fit_offsets(self.history.iloc[:0], 30) == 0).all())

    def test_saved_baseline_same_cohort_and_fold_boundaries(self):
        saved = (
            pd.read_csv(m.base.OUT / "공연별_비교.csv")
            .set_index(["검증", "공연일"])
            .sort_index()
        )
        old = (
            self.rows[self.rows.방법.eq(m.BASE)]
            .set_index(["검증", "공연일"])
            .sort_index()
        )
        self.assertEqual(len(old), 24)
        self.assertTrue(old.index.equals(saved.index))
        for now, then in [
            ("종료오차_분", "종료오차_분"),
            ("피크오차_분", "두 단계 학습_오차분"),
        ]:
            self.assertEqual(old[now].tolist(), saved[then].tolist())
        for _, row in self.rows[self.rows.방법.eq(m.FULL)].iterrows():
            target = self.targets.loc[row.공연일]
            used = self.history.loc[row.보정학습일.split("|")]
            self.assertFalse(used.가수ID.eq(target.가수ID).any())
            self.assertTrue(
                {*used.행사별칭, *used.투어ID}.isdisjoint(
                    {target.행사별칭, target.투어ID}
                )
            )
            if row.검증 == m.base.PAST:
                self.assertTrue((used.index < row.공연일).all())
                self.assertTrue(used.종료가용일.le(row.공연일).all())
            self.assertEqual(
                row.예측간격_분, old.loc[(row.검증, row.공연일), "예측간격_분"]
            )

    def test_cli_inputs_use_last_scheduled_night_even_if_it_has_no_label(self):
        show = dict(
            공연일="2025-12-28",
            가수ID="성시경",
            투어ID="PF279159",
            공연명="2025 성시경 연말 콘서트",
            시작_KST="18:00",
            러닝타임=120,
            주변행사수=3,
        )
        pred = m.predict_show(
            show, self.old, self.history, self.notices, show["공연일"]
        )
        self.assertTrue(pred["기념공지"] and pred["서울연속공연마지막"])
        self.assertFalse(pred["투어최종회차공지"])
        before_notice = m.predict_show(
            show, self.old, self.history, self.notices, "2025-01-01"
        )
        self.assertFalse(
            before_notice["기념공지"] or before_notice["서울연속공연마지막"]
        )
        show["공연일"] = "2025-12-25"
        live = m.predict_show(
            show, self.old, self.history, self.notices, show["공연일"]
        )
        row = self.rows[
            (self.rows.공연일 == show["공연일"])
            & (self.rows.검증 == m.base.PAST)
            & (self.rows.방법 == m.FULL)
        ].iloc[0]
        self.assertEqual(live["예측피크_KST"], row.예측피크_KST)
