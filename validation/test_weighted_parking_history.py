import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from validation import weighted_parking_history as model


class WeightedHistoryTest(unittest.TestCase):
    def test_half_weight_distances_and_missing_capacity(self):
        frame = pd.DataFrame(
            {
                "가수ID": list("AAAAB"),
                "종료시": [20, 20.5, 20.5, 20, 20],
                "비교용좌석수": [5000, 5000, 6184, np.nan, 5000],
            },
            index=[
                "2024-01-01",
                "2024-01-02",
                "2024-01-03",
                "2024-01-04",
                "2025-01-01",
            ],
        )
        target = frame.iloc[-1]
        weights = model.training_weights(frame, target, (30, 1184))
        np.testing.assert_allclose(weights.유사도, [1, 0.5, 0.25, 0, 1])
        self.assertEqual(
            weights.iloc[-1].학습가중치,
            model.training_weights(frame, target, None).iloc[-1].학습가중치,
        )
        unknown = model.training_weights(frame, frame.iloc[3], (30, 1184))
        self.assertEqual(unknown.학습가중치.iloc[:-1].sum(), 0)

    def test_capacity_counts_announced_venues_once_and_flags_outdoors(self):
        n = pd.DataFrame(
            {
                "날짜": ["a", "a", "a", "b"],
                "전날까지등록": ["1", "1", "0", "1"],
                "장소": ["올림픽홀", "올림픽홀", "핸드볼경기장", "핸드볼경기장|옥외"],
                "행사ID": list("1234"),
                "출처": ["site"] * 4,
            }
        )
        capacity = model.venue_sizes(n, ["a", "b", "c"])
        self.assertEqual(capacity.at["a", "비교용좌석수"], 2452)
        self.assertTrue(np.isnan(capacity.at["b", "비교용좌석수"]))
        self.assertEqual(capacity.at["c", "비교용좌석수"], 0)

    def test_december_outcomes_unavailable_during_model_selection_and_fit(self):
        source = model.previous.OUT
        with tempfile.TemporaryDirectory() as tmp:
            inputs, outputs = Path(tmp) / "inputs", Path(tmp) / "out"
            inputs.mkdir()
            for name in (
                "공연별_학습입력.csv",
                "공연별_검증입력.csv",
                "전체공연_학습판정.csv",
                "공원_공식일정_2024_2025.csv.gz",
                "학습용_5분곡선.csv",
                "검증_예측곡선.csv",
            ):
                (inputs / name).symlink_to(source / name)
            name = "차량_5분_2024_2025.csv.gz"
            traffic = pd.read_csv(source / name, index_col=0, parse_dates=True)
            traffic[traffic.index < model.previous.CUT].to_csv(inputs / name)
            # Withheld all December departures, including the file used to evaluate them.
            self.assertEqual(model.predict(inputs, outputs), 95)
            pred = pd.read_csv(outputs / "5분_예측.csv")
            self.assertEqual(len(pred), 432)
            audit = pd.read_csv(outputs / "공연별_학습가중치.csv")
            held = pd.read_csv(inputs / "공연별_검증입력.csv")
            self.assertFalse(set(held.가수ID) & set(audit.가수ID))
            self.assertFalse(set(held.투어ID) & set(audit.투어ID))
            # Compare with a fresh run using the complete traffic archive.
            other = Path(tmp) / "full"
            model.predict(source, other)
            for filename in (
                "가중치_선정.csv",
                "공연별_학습가중치.csv",
                "5분_예측.csv",
                "가중모델.json",
            ):
                self.assertEqual(
                    (outputs / filename).read_bytes(), (other / filename).read_bytes()
                )
