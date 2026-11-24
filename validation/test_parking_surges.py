"""저녁 분석 창에 부분 기록만 있을 때 실제 출차와 미확인을 구별한다."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from validation import parking_surges


class ParkingCoverageTest(unittest.TestCase):
    def test_partial_day_and_missing_next_day(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            days = root / "days.csv"
            days.write_text("날짜,요일,구분\n2025-08-01,금,대형 공연일\n2025-08-02,토,대형 공연일\n2025-08-03,일,대형 공연일\n")
            exits = root / "exits.csv"
            exits.write_text("분,출차\n2025-08-01 20:00,3\n2025-08-02 20:00,3\n2025-08-03 20:00,3\n")
            with mock.patch.object(parking_surges, "DAYS", days):
                result = parking_surges.surges(exits, 2.5).set_index("날짜")
            self.assertEqual(result.loc["2025-08-01", "비고"], "부분 기록·판정 보류")
            self.assertEqual(result.loc["2025-08-02", "비고"], "부분 기록·판정 보류")
            self.assertEqual(result.loc["2025-08-03", "비고"], "급증 없음")
