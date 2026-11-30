"""mode_share.py 시험: 공연일을 단독·여러 공연, 관객층으로 나누고 비율을 모으는 규칙. python3 -m unittest validation/test_mode_share.py"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mode_share as ms  # noqa: E402

KEYWORDS = {"가수A": ms.OLDER}


def subway(day, weekday, names, people, line5, line9, base=ms.WEEKDAY_BASE):
    return {"날짜": day, "요일": weekday, "공연명(올림픽공원 전체)": names, "최대관람객수": str(people),
            "하루승차_초과_올림픽공원(5호선)": str(line5), "하루승차_초과_올림픽공원(9호선)": str(line9), "기준": base}


def surge(day, share, cars=1000, t90=55):
    return {"날짜": day, "차량비율": str(share), "초과_출차_대": str(cars), "90%_분": str(t90)}


class ModeShareTest(unittest.TestCase):
    def test_show_count(self):
        self.assertEqual(ms.show_count("가수A 콘서트"), 1)
        self.assertEqual(ms.show_count("가수A 콘서트 / 가수B 투어 / 페스티벌"), 3)
        self.assertEqual(ms.show_count("2025-26 가수C LIVE TOUR ［ja / daumm］ - 서울"), 1)  # 제목 안 괄호 속 빗금은 세지 않음

    def test_audience(self):
        self.assertEqual(ms.audience("2025 가수A 콘서트", KEYWORDS), ms.OLDER)
        self.assertEqual(ms.audience("가수B 투어 / 2025 가수A 콘서트", KEYWORDS), ms.OLDER)
        self.assertEqual(ms.audience("가수B 투어", KEYWORDS), ms.OTHER)

    def test_rows_and_summary(self):
        days = [
            subway("2025-01-10", "금", "2025 가수A 콘서트", 10000, 1000, 2000),
            subway("2025-01-11", "토", "2025 가수A 콘서트", 10000, 4000, 8000, "참고: 주말 소규모 공연일"),
            subway("2025-01-17", "금", "가수B 월드 투어 [서울]", 10000, 2000, 5000),
            subway("2025-01-18", "토", "가수B 월드 투어 [서울] / 다른 공연장 행사", 12000, 3000, 6000, "참고: 주말 소규모 공연일"),
            subway("2025-01-24", "금", "공원 페스티벌", 15000, 3000, 6000),
            subway("2025-01-25", "토", "가수B 월드 투어 [서울]", 10000, 3000, 6000, "참고: 주말 소규모 공연일"),  # 출차 급증을 못 찾은 날
        ]
        surges = [surge("2025-01-10", .30), surge("2025-01-11", .32), surge("2025-01-17", .12), surge("2025-01-18", .20), surge("2025-01-24", .06)]
        sessions = [{"날짜": d, "공연명": "가수A 콘서트"} for d in ("2025-01-10", "2025-01-11")] + \
                   [{"날짜": d, "공연명": "가수B 월드 투어"} for d in ("2025-01-17", "2025-01-18", "2025-01-25")]
        rows = {r["날짜"]: r for r in ms.day_rows(days, surges, sessions, KEYWORDS)}
        self.assertEqual([rows[d]["구분"] for d in sorted(rows)], ["단독", "단독", "단독", "여러 공연", "KSPO DOME 아님", "단독"])
        self.assertEqual((rows["2025-01-10"]["관객층"], rows["2025-01-17"]["관객층"]), (ms.OLDER, ms.OTHER))
        self.assertEqual(rows["2025-01-10"]["지하철비율"], .3)
        self.assertEqual(rows["2025-01-25"]["차량비율"], "")
        summary = ms.summarize(list(rows.values()))
        self.assertEqual(summary["단독_차량비율"][ms.OLDER], {"일수": 2, "중앙값": .31, "최소": .30, "최대": .32})
        self.assertEqual(summary["단독_차량비율"][ms.OTHER]["일수"], 1)  # 급증을 못 찾은 날과 여러 공연 날은 빠짐
        # 지하철 비율은 평일(같은 요일 비공연일 기준)만: 주말의 1.2는 들어가지 않음
        self.assertEqual(summary["평일_단독_지하철비율"][ms.OLDER], {"일수": 1, "중앙값": .3, "최소": .3, "최대": .3})
        self.assertEqual(summary["여러_공연_차량비율(참고)"]["그 밖만"]["일수"], 1)
        text = ms.render(list(rows.values()), summary)
        self.assertIn("| 차량 비율 | 31% (30%\\~32%, 2일) | 12% (12%\\~12%, 1일) |", text)
        self.assertEqual(sum(1 for line in text.splitlines() if line.startswith("| 2025-")), 3)  # 단독이면서 차량 비율이 있는 날만 목록에


if __name__ == "__main__":
    unittest.main()
