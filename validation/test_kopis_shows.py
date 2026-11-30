"""kopis_shows.py 시험: KOPIS 회차 표기를 날짜별 시작 시각으로 풀고, 출차 급증과 맞추는 규칙. python3 -m unittest validation/test_kopis_shows.py"""
import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import kopis_shows as ks  # noqa: E402


def surge(day, name, onset, people=12000):
    return {"날짜": day, "공연명": name, "급증_시작": onset, "50%_분": "35.0", "90%_분": "55.0", "최대관람객수": str(people)}


class KopisShowsTest(unittest.TestCase):
    def test_runtime(self):
        self.assertEqual(ks.runtime_min("2시간 30분"), 150)
        self.assertEqual(ks.runtime_min("2시간"), 120)
        self.assertEqual(ks.runtime_min("1시간 30분"), 90)
        self.assertEqual(ks.runtime_min("90분"), 90)
        self.assertIsNone(ks.runtime_min(""))
        self.assertIsNone(ks.runtime_min("약 두 시간"))

    def test_sessions_by_weekday(self):
        got = ks.sessions("2025.01.10", "2025.01.12", "금요일(19:30), 토요일 ~ 일요일(15:00,19:30)")
        self.assertEqual(got, {date(2025, 1, 10): ["19:30"], date(2025, 1, 11): ["15:00", "19:30"], date(2025, 1, 12): ["15:00", "19:30"]})

    def test_sessions_skip_days_without_show_and_holidays(self):
        # 두 주에 걸친 공연: 금·토·일만 있고, 공휴일 회차(HOL)는 날짜를 알 수 없어 뺌
        got = ks.sessions("2025.05.09", "2025.05.18", "금요일(19:00), 토요일(18:00), 일요일(17:00), HOL(20:00)")
        self.assertEqual(sorted(d.day for d in got), [9, 10, 11, 16, 17, 18])
        self.assertEqual(got[date(2025, 5, 10)], ["18:00"])

    def test_session_rows_use_last_session(self):
        rows = ks.session_rows({"mt20id": "PF1", "prfnm": "A &amp; B 콘서트", "prfpdfrom": "2025.01.11", "prfpdto": "2025.01.11",
                                "prfruntime": "2시간", "dtguidance": "토요일(15:00,19:30)"})
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["공연명"], rows[0]["회차수"], rows[0]["마지막_시작"], rows[0]["러닝타임_분"], rows[0]["예정_종료"]),
                         ("A & B 콘서트", 2, "19:30", 120, "21:30"))
        blank = ks.session_rows({"mt20id": "PF2", "prfnm": "C", "prfpdfrom": "2025.01.11", "prfpdto": "2025.01.11", "prfruntime": "", "dtguidance": "토요일(18:00)"})
        self.assertEqual((blank[0]["러닝타임_분"], blank[0]["예정_종료"]), ("", ""))

    def test_analyze(self):
        shows = [
            {"날짜": "2025-01-10", "요일": "금", "공연명": "가수A 콘서트: 봄", "마지막_시작": "19:30", "러닝타임_분": "120"},
            {"날짜": "2025-01-11", "요일": "토", "공연명": "가수A 콘서트: 봄", "마지막_시작": "18:00", "러닝타임_분": ""},
            {"날짜": "2025-01-12", "요일": "일", "공연명": "가수A 콘서트: 봄", "마지막_시작": "17:00", "러닝타임_분": "120"},
            {"날짜": "2025-01-17", "요일": "금", "공연명": "가수B 투어", "마지막_시작": "20:00", "러닝타임_분": "120"},
            {"날짜": "2025-01-18", "요일": "토", "공연명": "가수B 투어", "마지막_시작": "15:00", "러닝타임_분": "120"},
            {"날짜": "2025-01-19", "요일": "일", "공연명": "가수B 투어", "마지막_시작": "17:00", "러닝타임_분": "120"},
        ]
        surges = [
            surge("2025-01-10", "2025 가수A 콘서트 〈봄〉", "22:10"), surge("2025-01-11", "2025 가수A 콘서트 〈봄〉", "20:50"),
            surge("2025-01-12", "다른 공연장의 큰 행사", "19:55"),  # 그날 가장 큰 공연이 다른 공연
            surge("2025-01-17", "가수B 투어 [서울]", "00:10"),  # 자정을 넘긴 급증
            surge("2025-01-18", "가수B 투어 [서울]", "20:30"),  # 15:00 시작인데 330분 뒤 → 회차 시각 오류 의심
            {"날짜": "2025-01-19", "공연명": "가수B 투어 [서울]", "급증_시작": "", "50%_분": "", "90%_분": "", "최대관람객수": ""},  # 급증 못 찾은 날은 빠짐
        ]
        rows = {r["날짜"]: r for r in ks.analyze(shows, surges)}
        self.assertEqual(sorted(rows), ["2025-01-10", "2025-01-11", "2025-01-12", "2025-01-17", "2025-01-18"])
        self.assertEqual((rows["2025-01-10"]["시작→급증_분"], rows["2025-01-10"]["급증−예정종료_분"], rows["2025-01-10"]["제외"]), (160, 40, ""))
        self.assertEqual((rows["2025-01-11"]["시작→급증_분"], rows["2025-01-11"]["급증−예정종료_분"]), (170, ""))
        self.assertEqual(rows["2025-01-12"]["제외"], "그날 가장 큰 공연이 다른 공연")
        self.assertEqual((rows["2025-01-17"]["시작→급증_분"], rows["2025-01-17"]["제외"]), (250, ""))
        self.assertEqual(rows["2025-01-18"]["제외"], "회차 시각 오류 의심")
        summary = ks.summarize(list(rows.values()))
        self.assertEqual((summary["겹친_날"], summary["쓴_날"]), (5, 3))
        self.assertEqual(summary["시작→출차_급증_분"]["중앙값"], 170)
        self.assertEqual(summary["급증_시작−예정_종료_분"]["일수"], 2)
        self.assertEqual(summary["같은_공연_회차_사이_차이_분"]["최대"], 10)


if __name__ == "__main__":
    unittest.main()
