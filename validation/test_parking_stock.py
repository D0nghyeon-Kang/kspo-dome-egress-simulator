import unittest

import numpy as np
import pandas as pd

from validation import (
    compare_parking_stock as compare,
    forecast_parking_stock as live,
    parking_stock as stock,
)


class StockTest(unittest.TestCase):
    def test_ledger_matches_only_events_before_cutoff(self):
        times = pd.date_range("2025-01-01 23:55", periods=4, freq="5min")
        entered = pd.DatetimeIndex(
            [times[0], times[1], times[1], times[0] - pd.Timedelta(days=4)]
        )
        left = pd.DatetimeIndex([times[1], times[1], times[3], times[2]])
        counts = stock.interval_counts(times, entered, left)
        self.assertEqual(counts.tolist(), [1, 2, 2, 1])
        for t, count in zip(times, counts, strict=True):
            self.assertEqual(count, (entered < t).sum() - (left < t).sum())
            # Moving any future departure even later leaves the current input unchanged.
            shifted = left.where(left < t, left + pd.Timedelta(hours=5))
            self.assertEqual(
                count, stock.interval_counts(pd.DatetimeIndex([t]), entered, shifted)[0]
            )

    def test_controls_same_weekday_no_show_and_december_embargo(self):
        start = pd.Timestamp("2025-12-28 18:00")
        all_days = pd.date_range("2025-09-01", "2025-12-28")
        blocked = {pd.Timestamp("2025-11-23")}
        picked = stock.controls(start, all_days, blocked)
        self.assertEqual(len(picked), 8)
        self.assertTrue(
            all(
                x.weekday() == 6 and x not in blocked and x < pd.Timestamp("2025-12-01")
                for x in picked
            )
        )

    def test_gate_reweight_keeps_tied_peaks_in_volume_mode(self):
        cur = np.array([8.0, 8.0, 2.0])
        hist = np.array([[0.0, 0.0], [1.0, 0.3]])
        residuals = np.array([[2.0, 3.0, 1.0], [4.0, 1.0, 9.0]])
        joint, v = compare.recent_curves(
            cur, residuals, np.array([0.5, 0.5]), hist, hist[1]
        )
        self.assertAlmostEqual(v.sum(), joint.sum())
        np.testing.assert_allclose(v / v.sum(), cur / cur.sum())
        self.assertEqual(v[0], v[1])
        with self.assertRaises(ValueError):
            compare.stock_features([1.5] * len(stock.GATES), [1] * len(stock.GATES))

    def test_future_entry_point_reproduces_held_out_show(self):
        data = stock.model.ParkingData((2022, 2023), returning_history=True)
        day = "2025-12-25"
        x = data.test.loc[day]
        r = data.meta.loc[day]
        show = dict(
            공연일=day,
            시작_KST=pd.Timestamp(r.시작).strftime("%H:%M"),
            가수ID=x.가수ID,
            투어ID=x.투어ID,
            공연명=r.공연명,
            공휴일=True,
            주변행사수=int(x.주변행사수),
            러닝타임=x.러닝타임,
        )
        old = (
            pd.read_csv(compare.intake.OUT / "61회_5분예측.csv")
            .query("공연일 == @day")
            .시작직전출차_대
        )
        f = dict(
            공연일=day,
            시작_KST=r.시작,
            예정종료_KST=r.종료,
            가수ID=x.가수ID,
            투어ID=x.투어ID,
            방법="직전 2시간 입차 총량 보정",
            보정근거={"로그입차배율": compare.intake_x(data, day)},
            **{"5분출차_대": old.tolist()},
        )
        counts = pd.read_csv(stock.OUT / "공연별_입차문잔류.csv").query(
            "공연일 == @day"
        )
        expected = pd.read_csv(stock.OUT / "회차별_5분예측.csv").query("공연일 == @day")
        for mode, name in [("curve", compare.SHORT), ("volume", compare.VOLUME)]:
            result = live.update(f, show, counts, mode)
            np.testing.assert_allclose(result["5분출차_대"], expected[name], atol=1e-8)
            dates = result["선택"]["잔류학습일"].split("|")
            self.assertTrue(data.available.loc[dates].lt(stock.model.b.CUT).all())
            self.assertFalse(data.matches(data.train.loc[dates], x)[0].any())
        with self.assertRaises(ValueError):
            live.update(f, show, counts.iloc[:-1], "volume")
