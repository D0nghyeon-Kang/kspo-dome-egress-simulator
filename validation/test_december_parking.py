import tempfile
import unittest
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from validation import december_parking as model


class DecemberParkingTest(unittest.TestCase):
    def test_no_control_window_may_cross_into_holdout(self):
        show = date(2025, 12, 5)
        candidates = {
            date(2025, 11, 28),
            date(2025, 11, 29),
            date(2025, 11, 30),
            date(2025, 12, 1),
            date(2025, 12, 2),
        }
        refs = model.controls_for(
            show, pd.Timestamp("2025-12-05 22:30"), candidates, set()
        )
        self.assertEqual(refs, [date(2025, 11, 28), date(2025, 11, 29)])

    def test_replacing_december_departures_cannot_change_any_forecast(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inputs, output, control = root / "inputs", root / "output", root / "control"
            inputs.mkdir()
            for name in (
                "인구_교통_기상_시간별.csv.gz",
                "공휴일_2025.csv",
                "공원_공식일정_2024_2025.csv.gz",
            ):
                (inputs / name).symlink_to(model.OUT / name)
            name = "차량_5분_2024_2025.csv.gz"
            cars = pd.read_csv(model.OUT / name, index_col=0, parse_dates=True)
            mask = cars.index >= model.CUT
            cars.loc[mask, "출차"] = np.arange(mask.sum()) % 29
            cars.to_csv(inputs / name)
            model.run(control)
            model.run(output, inputs)
            for name in (
                "회귀모델.json",
                "공연별_학습입력.csv",
                "학습용_5분곡선.csv",
                "검증_예측곡선.csv",
            ):
                self.assertEqual(
                    (control / name).read_bytes(), (output / name).read_bytes(), name
                )
            name = "모델별_성능.csv"
            self.assertNotEqual(
                (control / name).read_bytes(), (output / name).read_bytes()
            )
            train = pd.read_csv(output / "공연별_학습입력.csv")
            test = pd.read_csv(output / "공연별_검증입력.csv")
            self.assertTrue(train.공연일.lt("2025-12-01").all())
            self.assertEqual(test.공연일.nunique(), 12)
            for column in ("가수ID", "투어ID"):
                self.assertFalse(set(train[column]) & set(test[column]))
