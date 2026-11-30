import copy
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from datetime import date, datetime, timedelta
from unittest.mock import patch

import numpy as np

from validation import (
    compare_parking_curves as m,
    end_history as history,
    forecast_parking as future,
)
from validation import parking_event_bins as eb, parking_notices as notices


def example(day="2025-02-02", tour="A"):
    e = eb.CalendarDay(
        date.fromisoformat(day), tour, tour, "17:00", "17:00", "19:00", 2, 9000, "", ""
    )
    return m.Case(e, eb.at(e.day, e.end), 120, 100, np.ones(36), np.full(36, 12))


class RefinementTest(unittest.TestCase):
    def test_projection_adjusts_only_necessary_bins_and_preserves_totals(self):
        y = [1, 30, 6, 2, 10, 3]
        x = m.project_peak(y, [0, 0, 8, 3, 8, 2])
        self.assertEqual(m.peaks(x), [[10, 15], [20, 25]])
        np.testing.assert_array_equal(x[[0, 3, 5]], [1, 2, 3])
        self.assertAlmostEqual(sum(x), sum(y))
        self.assertAlmostEqual(x[2], (6 + 10 + 30 + 1) / 3)
        np.testing.assert_array_equal(m.project_peak([1, 5, 0], [0, 1, 0]), [1, 5, 0])
        np.testing.assert_array_equal(m.project_peak([0, 0], [1, 0]), [0, 0])
        with self.assertRaises(ValueError):
            m.project_peak([1, 2], [0, 0])
        for peak in [[1, 1, 1], [0, 1, 0], [2, 0, 2]]:
            for y in [[2, 2, 2], [0, 10, 0], [0, 0, 10]]:
                x = m.project_peak(y, peak)
                self.assertEqual(m.peaks(x), m.peaks(peak))
                self.assertAlmostEqual(sum(x), sum(y))
                self.assertTrue(all(x >= 0))

    def test_notice_times_are_source_and_date_specific(self):
        text = "11월 10일(월) 오후 7시30분, 11월 13일(목) 오후 7시30분"
        d = date(2025, 11, 10)
        self.assertEqual(notices.dated_starts(text, d), ["19:30"])
        self.assertIsNone(notices.dated_starts(text + " (취소)", d))
        self.assertIsNone(notices.dated_starts(text.replace("월)", "일)"), d))
        rows = [{"날짜": str(d), "행사ID": "1", "전날까지등록": "0"}]
        self.assertFalse(notices.notices_by_date(rows)[str(d)])
        row = {"행사ID": "1", "공지_시간원문": "주말 공연"}
        rules = {
            ("1", "주말 공연"): [
                {"월또는월일": "*", "요일": "공휴일", "시작목록": "11:00"}
            ]
        }
        self.assertEqual(notices.starts(row, d, rules, {d}), ["11:00"])
        self.assertEqual(notices.starts(row, d, rules, set()), [])
        self.assertIsNone(
            notices.starts({**row, "공지_시간원문": "시간 변경"}, d, rules, {d})
        )

    def test_overlap_unknown_falls_back_and_temperature_is_previous_hour(self):
        a, b = example(), example()
        b.event.nearby = 4
        a.overlap, b.overlap = 0, 0
        self.assertEqual(m.distance(a, b, use_overlap=True), 0)
        b.overlap = None
        self.assertEqual(m.distance(a, b, use_overlap=True), 2)
        rows = [
            {
                "ISSUED_DATE": f"2025-02-02 {t}:00",
                "COLLECTED_DATE": "2026-08-31",
                "기온": v,
            }
            for t, v in [("16:00", "0"), ("17:00", "13"), ("18:00", "20")]
        ]
        m.add_temperature([a], rows)
        self.assertEqual(a.temperature, 0)
        b.temperature = 10
        self.assertEqual(m.distance(a, b, use_weather=True), 3)
        m.add_temperature([a], [])
        self.assertIsNone(a.temperature)

    def test_advance_mode_never_uses_target_observations_or_future_neighbors(self):
        a, b, c = (
            example("2025-03-01", "other"),
            example("2025-07-01", "same"),
            example("2026-12-28", "future"),
        )
        e = example("2026-11-29", "same").event
        counts = {s: np.ones((2, eb.SIZE), dtype=int) for s in eb.NAMES}
        parking = eb.Parking(counts)
        fixed = [0] * 14 + [12] * 6 + [0] * 16
        with patch.object(
            m.pf, "replay", return_value=[{"60분보정": {"5분_출차대수": fixed}}]
        ):
            rs = future.forecast(
                e, [a, b, c], [date(2025, 2, 10), date(2025, 2, 12)], set(), parking
            )
        self.assertEqual(len(rs), 36)
        self.assertEqual({r["참조공연"] for r in rs}, {"other@2025-03-01"})
        self.assertAlmostEqual(sum(r["예측출차_대"] for r in rs), 36 * 12)
        self.assertEqual(sum(r["공동피크"] for r in rs), 6)

    def test_saved_curve_scores_only_complete_minute_window(self):
        end = datetime(2025, 11, 10, 21, 40)
        rows = [
            {
                "예측기준종료_KST": str(end),
                "5분시작_KST": str(end + timedelta(minutes=i * 5)),
                "예측출차_대": 10,
            }
            for i in range(36)
        ]
        actual = [
            {
                "시각_KST": (end + timedelta(minutes=i)).strftime(eb.STAMP),
                "전체_출차대수": 2,
            }
            for i in range(180)
        ]
        with TemporaryDirectory() as folder:
            predicted, counts = Path(folder) / "p.csv", Path(folder) / "a.csv"
            eb.write_csv(predicted, rows)
            eb.write_csv(counts, actual[:-1])
            result = future.score_saved(predicted, counts)
            self.assertEqual(result["수록_분"], 179)
            self.assertIsNone(result["5분출차_MAE_대"])
            eb.write_csv(counts, actual)
            result = future.score_saved(predicted, counts)
            self.assertEqual(result["관측3시간_대"], 360)
            self.assertEqual(result["5분출차_MAE_대"], 0)
            eb.write_csv(predicted, rows[:-1] + [rows[0]])
            with self.assertRaises(ValueError):
                future.score_saved(predicted, counts)

    def test_end_evidence_must_be_available_and_from_same_tour(self):
        r = {
            "투어ID": "T",
            "공식시작_KST": "2026-11-27 19:00",
            "공식예정종료_KST": "2026-11-27 21:10",
            "확인종료_KST": "2026-11-27 21:25",
            "사용가능_KST": "2026-11-28 16:44",
        }
        start = datetime(2026, 11, 29, 17)
        planned = start.replace(hour=19, minute=10)
        late = {
            **r,
            "사용가능_KST": "2026-12-01 10:00",
            "확인종료_KST": "2026-11-27 23:45",
        }
        rows = [r, late, {**r, "투어ID": "other"}]
        self.assertEqual(
            history.estimate("T", start, planned, datetime(2026, 11, 28, 12), rows)[0],
            planned,
        )
        end, _, refs = history.estimate(
            "T", start, planned, datetime(2026, 11, 28, 20), rows
        )
        self.assertEqual((end, refs), (planned.replace(minute=25), [r]))
        self.assertEqual(history.estimate("T", start, None, start, [r])[0], end)

    def test_alternative_preserves_old_snapshot_and_shifts_all_tied_peaks(self):
        snap = {
            "공연": "A",
            "회차": "1129_A",
            "고정_시각": "2026-11-28 17:00",
            "조건": [{"이름": "기본", "50%_빠진_분": 20.5, "90%_빠진_분": 40}],
        }
        original = copy.deepcopy(snap)
        parking = {
            "조건": [
                {"이름": "기본", "60분보정": {"피크_구간_분": [[5, 10], [15, 25]]}}
            ]
        }
        s = [
            {
                "날짜": "2026-11-29",
                "마지막_시작": "23:00",
                "예정_종료": "01:00",
                "공연명": "A",
                "KOPIS_ID": "T",
                "회차수": "1",
            }
        ]
        start = datetime(2026, 11, 29, 23)
        alt = history.alternative(
            snap, parking, start, datetime(2026, 11, 28, 22), s, []
        )
        self.assertEqual(alt["조건"][0]["공원50%_KST"], "2026-11-30 01:20:30")
        self.assertEqual(
            alt["조건"][0]["출차공동피크_KST"][1][1], "2026-11-30 01:25:00"
        )
        self.assertEqual(snap, original)
        with self.assertRaises(ValueError):
            history.alternative(snap, parking, start, start, s, [])
