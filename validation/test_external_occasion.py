import unittest

import pandas as pd

from validation import external_occasion as external


class ExternalOccasionTest(unittest.TestCase):
    def test_off_grid_midnight_ties_and_incomplete_source(self):
        index = pd.date_range("2023-09-22", periods=3 * 288, freq="5min")
        raw = pd.DataFrame({"입차기준일수록": True, "출차": 1}, index=index)
        end = pd.Timestamp("2023-09-23 23:46")
        raw.loc[["2023-09-23 23:45", "2023-09-24 02:45"], "출차"] = 30
        raw.loc[["2023-09-24 00:10", "2023-09-24 01:00"], "출차"] = 15
        result = external.observed_peak(raw, end)
        self.assertEqual(result["전체관측구간수"], 35)
        self.assertEqual(result["관측피크_KST"], pd.Timestamp("2023-09-24 00:10"))
        self.assertEqual(result["공동피크_KST"], "2023-09-24 00:10|2023-09-24 01:00")
        raw.loc["2023-09-22 12:30", "입차기준일수록"] = False
        with self.assertRaisesRegex(ValueError, "수록 불완전"):
            external.observed_peak(raw, end)

    def test_holdouts_groups_publication_dates_and_evidence_tiers(self):
        model = external.model
        scores, rows, _, _ = external.compare()
        self.assertFalse(rows.공연일.eq("2022-12-22").any())
        self.assertEqual(scores.at["2022-12-22", "관측피크_KST"].day, 23)
        self.assertTrue(
            rows[rows.판정.eq(external.DERIVED)].공연일.eq("2025-01-12").all()
        )
        _, _, original, evidence, _ = model.load()
        keys = pd.read_csv(
            model.RAW / "external_occasion_sessions.csv", index_col="공연일"
        )
        for _, r in rows.iterrows():
            target = keys.loc[r.공연일]
            for dates, hist, available in (
                (r.기존종료학습일, original, "종료가용일"),
                (r.간격학습일, original, "간격가용일"),
                (r.보정학습일, evidence, "종료가용일"),
            ):
                refs = hist.loc[dates.split("|") if dates else []]
                self.assertTrue(refs.index.intersection(scores.index).empty)
                self.assertFalse(refs.가수ID.eq(target.가수ID).any())
                self.assertTrue(
                    {target.투어ID, target.KOPIS_ID}.isdisjoint(
                        {*refs.행사별칭, *refs.투어ID}
                    )
                )
                if r.검증 == model.base.PAST:
                    self.assertTrue((refs.index < r.공연일).all())
                    self.assertTrue(refs[available].le(r.공연일).all())
        direct = rows[rows.판정.eq(external.DIRECT)]
        for _, group in direct.groupby(["검증", "방법"]):
            self.assertEqual(len(group), 4)
            self.assertEqual(group.가수.nunique(), 3)
