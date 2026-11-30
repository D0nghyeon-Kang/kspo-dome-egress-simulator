"""Protect the fixed evaluation window and the separation of retrospective evidence."""

from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

import numpy as np
import pandas as pd

if __package__:
    from . import encore_parking as e
else:
    import encore_parking as e


class EncoreParkingTests(TestCase):
    def test_fractional_intervals_across_midnight(self):
        grid = pd.date_range("2025-11-20 23:30", periods=37, freq="5min")
        traffic = pd.DataFrame(
            {"출차": np.arange(37), "입차기준일수록": True}, index=grid
        )
        result = e.observed_window(traffic, grid[0] + pd.Timedelta(minutes=2.5))
        np.testing.assert_allclose(result, np.arange(36) + 0.5)
        traffic.loc[grid[-1], "입차기준일수록"] = False
        with self.assertRaises(ValueError):
            e.observed_window(traffic, grid[0] + pd.Timedelta(minutes=2.5))

    def test_holdout_clocks_and_counts_do_not_change_prospective_forecasts(self):
        read_csv = pd.read_csv

        def alter_holdout(file, *args, **kwargs):
            frame = read_csv(file, *args, **kwargs)
            if Path(file).name == "encore_evidence_december_2025.csv":
                frame.loc[frame.공연일.eq("2025-12-25"), "종료시각기록"] = "21:05"
            elif Path(file).name == "검증_관측과예측.csv":
                frame["관측출차_대"] = 14
            elif Path(file).name == "차량_5분_2024_2025.csv.gz":
                frame.loc[frame.index >= e.base.CUT, "출차"] = 14
            return frame

        with (
            TemporaryDirectory() as temp,
            mock.patch.object(e, "OUT", Path(temp)),
            redirect_stdout(StringIO()),
        ):
            original, _ = e.run()
            names = [
                "5분_사전예측.csv",
                "사전예측_모델.json",
                "12월이전_미학습가수_재검증.csv",
            ]
            frozen = {name: (e.OUT / name).read_bytes() for name in names}
            with mock.patch.object(pd, "read_csv", side_effect=alter_holdout):
                altered, _ = e.run()
            for name, expected in frozen.items():
                self.assertEqual((e.OUT / name).read_bytes(), expected)
            day = original.공연일.eq("2025-12-25")
            self.assertFalse(
                original.loc[day, e.REPLAY].equals(altered.loc[day, e.REPLAY])
            )
            self.assertTrue(altered.관측출차_대.eq(14).all())
            self.assertTrue(
                original.loc[original.공연일.eq("2025-12-26"), e.REPLAY].isna().all()
            )
