import unittest
import numpy as np
import pandas as pd
from validation import station_arrivals_2024 as s


class StationArrivalsTest(unittest.TestCase):
    def test_only_two_completed_hours(self):
        day = "2024-04-05"
        metro = {(s.rail.STATION9, "하차", day): {17: 10, 18: 20, 19: 9999}}
        bins = pd.date_range(day + " 17:00", periods=36, freq="5min")
        parking = pd.DataFrame({"입차": 1, "입차기준일수록": True}, index=bins)
        np.testing.assert_equal(s.entry_signal(metro, parking, day, 19), [30, 24])

    def test_group_balance_and_disjoint_year_artist_and_tour(self):
        train = pd.read_csv(s.OUT / "2025_고정학습.csv")
        held = pd.read_csv(s.OUT / "2024_회차판정과예측.csv").query("판정 == '평가'")
        self.assertTrue(train.날짜.str.startswith("2025-").all())
        self.assertTrue(held.공연일.str.startswith("2024-").all())
        self.assertTrue(set(train.가수ID).isdisjoint(held.가수ID))
        self.assertTrue(set(train.투어ID).isdisjoint(held.투어ID))
        repeated = pd.concat([train, train[train.투어ID == train.iloc[0].투어ID]])
        np.testing.assert_allclose(s.fit(repeated), s.fit(train))
        for r in held.itertuples():
            self.assertTrue(
                all(
                    pd.Timestamp(d) + pd.Timedelta(days=1) < pd.Timestamp(r.공연일)
                    for d in r.비교일.split("|")
                )
            )
        np.testing.assert_allclose(
            held.오차감소_pp,
            100
            * (
                (held.기존모델 - held.자료역비중).abs()
                - (held.유입모델 - held.자료역비중).abs()
            ),
        )

    def test_midnight_and_duplicate_direction_dates(self):
        metro = s.read_2024()
        for day in ["2024-03-21", "2024-03-22", "2024-06-21", "2024-06-22"]:
            self.assertNotIn((s.rail.STATION9, "승차", day), metro)
        self.assertNotIn(24, metro[(s.rail.STATION9, "승차", "2024-03-20")])
        self.assertEqual(
            metro[(s.rail.STATION9, "승차", "2024-03-29")][24],
            metro[(s.rail.STATION9, "승차", "2024-03-30")][0],
        )
