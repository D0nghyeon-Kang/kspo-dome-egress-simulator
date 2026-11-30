"""subway_after_show.py 시험: 평소 승차를 빼고 공연 뒤 시간대만 더하는 규칙, 타는 시각 계산. python3 -m unittest validation/test_subway_after_show.py"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mode_share as ms  # noqa: E402
import subway_after_show as sa  # noqa: E402


def line9(day, kind, values):
    """values: {시: 인원}. 나머지 시간은 0."""
    return {"날짜": day, "역": sa.STATION9, "구분": kind, **{f"{h:02d}-{h + 1:02d}시": str(values.get(h, 0)) for h in range(24)}}


def line5(day, values, late=0):
    return {"날짜": day, "역": sa.STATION5, **{f"{h}-{h + 1}시간대": str(values.get(h, 0)) for h in range(18, 24)}, "24시이후": str(late)}


QUIET = [f"2025-03-{d:02d}" for d in range(3, 15)]  # 평소 날 12일(모두 같은 요일로 둠)
CLASSES = [{"날짜": d, "요일": "금", "구분": "비공연일"} for d in QUIET]


class SubwayAfterShowTest(unittest.TestCase):
    def setUp(self):
        nine = [line9(d, "승차", {21: 100, 22: 100, 23: 50}) for d in QUIET] + [line9(d, "하차", {17: 200, 18: 200, 19: 200}) for d in QUIET]
        five = [line5(d, {21: 40, 22: 40, 23: 20}) for d in QUIET]
        # 공연일: 22:20에 출차 급증 시작. 22시대에 9호선 3,100·5호선 1,040, 23시대에 1,050·520, 자정 넘어 9호선 100·5호선 50
        nine += [line9("2025-03-21", "승차", {21: 100, 22: 3100, 23: 1050}), line9("2025-03-22", "승차", {0: 100}),
                 line9("2025-03-21", "하차", {16: 1200, 17: 1200, 18: 1200, 19: 800})]
        five += [line5("2025-03-21", {21: 40, 22: 1040, 23: 520}, late=50)]
        self.counts = sa.hourly(nine, five)
        self.base = sa.baselines(self.counts, CLASSES)
        self.day = {"날짜": "2025-03-21", "요일": "금", "공연": "가수B 투어", "구분": "단독", "관객층": ms.OTHER, "최대관람객수": 10000}

    def test_baseline_and_midnight(self):
        self.assertEqual(self.base[(sa.STATION9, "승차", "금")][22], 100)
        self.assertEqual(self.base[(sa.STATION9, "승차", "토")][22], 100)  # 비공연일이 없는 요일은 전체 평균
        self.assertEqual(self.counts[(sa.STATION9, "승차", "2025-03-21")][24], 100)  # 다음 날 00-01시
        self.assertEqual(self.counts[(sa.STATION5, "승차", "2025-03-21")][24], 50)

    def test_after_show(self):
        row = sa.day_rows([self.day], self.counts, self.base, [{"날짜": "2025-03-21", "급증_시작": "22:20"}], {"2025-03-21": "19:00"})[0]
        self.assertEqual((row["9호선_공연뒤_승차"], row["5호선_공연뒤_승차"]), (4100, 1550))  # 3000+1000+100, 1000+500+50
        self.assertEqual(row["역_이용_비율"], .565)
        self.assertEqual(row["9호선_몫"], round(4100 / 5650, 3))
        self.assertEqual(row["첫_시간대까지_분"], 40)
        self.assertEqual(row["첫_시간대_비율"], round(4000 / 5650, 3))
        self.assertEqual(row["둘째_시간대까지_비율"], round(5500 / 5650, 3))
        self.assertEqual(row["9호선_공연전_하차_비율"], .38)  # 19시 시작: 16~19시대 하차 4,400 − 평소 600 = 3,800

    def test_without_onset_uses_last_show_hour_and_is_left_out_of_summary(self):
        surge = [{"날짜": "2025-03-21", "급증_시작": "", "마지막공연시간대": "22"}]
        rows = sa.day_rows([self.day], self.counts, self.base, surge, {})
        self.assertEqual((rows[0]["기준_출처"], rows[0]["첫_시간대까지_분"], rows[0]["9호선_공연뒤_승차"]), ("마지막 공연 시간대", "", 4100))
        self.assertEqual(sa.summarize(rows)["단독_공연일"], 0)

    def test_fit_and_curve(self):
        got = sa.fit([(10000, 6000), (12000, 7000), (14000, 8000)])
        self.assertEqual((got["기울기"], got["절편"], got["설명력_R2"]), (.5, 1000, 1.0))
        self.assertIsNone(sa.fit([(1, 1), (2, 2)]))
        rows = [{"첫_시간대까지_분": 40, "첫_시간대_비율": .7, "둘째_시간대까지_비율": .97}, {"첫_시간대까지_분": 10, "첫_시간대_비율": .1, "둘째_시간대까지_비율": .8},
                {"첫_시간대까지_분": "", "첫_시간대_비율": "", "둘째_시간대까지_비율": ""}]
        curve = {b["급증_시작_뒤_분"]: b for b in sa.timing_curve(rows)}
        self.assertEqual((curve["0~15"]["탄_비율_중앙값"], curve["30~45"]["탄_비율_중앙값"], curve["60~75"]["탄_비율_중앙값"], curve["90~120"]["탄_비율_중앙값"]), (.1, .7, .8, .97))


if __name__ == "__main__":
    unittest.main()
