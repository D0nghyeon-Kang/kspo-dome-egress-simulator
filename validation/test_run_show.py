"""run_show.py 시험: 예측을 고정하고, 가짜 실측으로 비교가 맞게 나오는지. python3 -m unittest validation/test_run_show.py"""
import json
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compare_population as cp  # noqa: E402
import run_show as rs  # noqa: E402

END = datetime(2026, 11, 27, 21, 30)


def fake_points(curve, people=9000, start=-150, stop=150):
    """예측 곡선대로 빠지는 공원 인구(5분 간격, 서울시 자료처럼 500명 단위)."""
    out = []
    for minute in range(start, stop + 1, 5):
        mid = round((21000 - people * (cp.model_frac_at(curve, minute) if minute > 0 else 0)) / 500) * 500
        out.append((END + timedelta(minutes=minute), mid - 1000, mid + 1000, mid))
    return out


class RunShowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.prediction = rs.predict("조용필")

    def test_prediction_has_three_conditions_with_real_layout(self):
        names = [c["이름"] for c in self.prediction["조건"]]
        self.assertEqual(names, ["기본(C1127) · 균등", "보정(R1127) · 균등", "보정(R1127) · 중간 집중", "정체 모델(J1127)"])
        for c in self.prediction["조건"]:
            self.assertEqual(c["관객_수"], 11033)  # 플로어 A~J 2,116 + 예매 1층 4,154 + 예매 2층 4,681 + 휠체어석 82
            self.assertAlmostEqual(sum(c["게이트별_인원"].values()), 11033, delta=2)  # 게이트마다 반올림한 값의 합
            self.assertAlmostEqual(c["곡선_분별_누적비율"][-1], 1.0, places=3)
            self.assertEqual(c["곡선_분별_누적비율"][:5], [0.0] * 5)  # 공원 밖까지 도보 5분 전에는 아무도 안 빠짐
        base, uniform, centered, jam = self.prediction["조건"]
        self.assertLess(jam["전원_퇴장_분(문 기준)"], 20)  # 정체 모델: 건물은 20분 안에 비고, 그 뒤는 공원 안 체류
        self.assertGreater(jam["90%_빠진_분"], base["90%_빠진_분"])
        self.assertLess(base["90%_빠진_분"], uniform["90%_빠진_분"])
        self.assertLess(centered["90%_빠진_분"], uniform["90%_빠진_분"])  # 가운데에 몰리면 90%에 더 빨리 닿음
        self.assertNotEqual(base["입력_지문"], uniform["입력_지문"])

    def test_evaluate_finds_the_condition_the_data_came_from(self):
        for target in self.prediction["조건"]:
            points = fake_points(rs.curve_of(target))
            result = rs.evaluate(points, END, self.prediction, uncertainty=2)
            self.assertEqual(result["가장_가까운_조건"], target["이름"])
            row = next(r for r in result["조건별"] if r["이름"] == target["이름"])
            self.assertLess(row["평균_차이_%p"], 3.0)
            self.assertEqual(result["실측"]["빠진_인원"], 9000)
            self.assertEqual(sum(result["종료_시각을_옮겼을_때"]["횟수"].values()), 5)
            self.assertEqual(rs.coverage(points, END), [])

    def test_new_performance_works_without_registration_and_uses_same_audience(self):
        spec = json.loads((rs.ROOT / "web/data/공연입력_예시.json").read_text())
        forecast = rs.predict(spec["공연명"], spec=spec, compare_plans=True)
        self.assertEqual(len(forecast["조건"]), 2)
        for condition in forecast["조건"]:
            self.assertEqual(condition["관객_수"], spec["예상관객_명"])
            self.assertEqual(condition["문통과_시각"]["90%_구간_KST"][1][:10], "2026-12-06")
        pairs = forecast["시차퇴장_비교"]["조건별"]
        self.assertEqual(len(pairs), 6)
        for profile in ("uniform", "centered"):
            selected = [p for p in pairs if p["출발분포"] == profile]
            self.assertEqual([p["준수율"] for p in selected], [0.5, 0.75, 1])
            self.assertTrue(all(p["기본"] == selected[0]["기본"] for p in selected))
        with self.assertRaises(ValueError):
            rs.predict("오류", spec={**spec, "예상관객_명": 999999})
        same = rs.predict("무시차", spec={**spec, "시차_분": {}}, compare_plans=True)
        self.assertTrue(all(not any(pair["차이"].values()) for pair in same["시차퇴장_비교"]["조건별"]))

    def test_custom_announcement_uses_one_second_steps_and_half_minute_cues(self):
        spec = json.loads((rs.ROOT / "web/data/공연입력_예시.json").read_text())
        spec.update({"시차_방식": "안내방송", "계산간격_초": 1, "시차_분": {"Z2-": 1.5}})
        pairs = rs.predict(spec["공연명"], spec=spec, compare_plans=True)["시차퇴장_비교"]
        self.assertEqual((pairs["시차_방식"], pairs["계산간격_초"], len(pairs["조건별"])), ("안내방송", 1, 6))
        for bad in [{"계산간격_초": True}, {"시차_분": {"Z2-": .25}}, {"시차_방식": None}]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                rs.predict(spec["공연명"], spec={**spec, **bad})

    def test_coverage_reports_missing_data(self):
        curve = rs.curve_of(self.prediction["조건"][1])
        late_start = rs.coverage(fake_points(curve, start=10), END)
        self.assertTrue(any("이전 자료가 없습니다" in note for note in late_start))
        early_stop = rs.coverage(fake_points(curve, stop=40), END)
        self.assertTrue(any("60분까지의 자료가 없습니다" in note for note in early_stop))
        holes = [p for p in fake_points(curve) if not END + timedelta(minutes=10) < p[0] < END + timedelta(minutes=30)]
        self.assertTrue(any("빈 구간" in note for note in rs.coverage(holes, END)))

    def test_venue_summary_uses_door_counts_and_preserves_tied_peak_bins(self):
        counts = {"동": [1, 3, 0], "서": [3, 1, 2]}
        result = rs.gate_counts.venue_summary({"관객_수": 10, rs.gate_counts.PREDICTION_KEY: counts})
        self.assertEqual(result["50%_구간_분"], [5, 10])
        self.assertEqual(result["90%_구간_분"], [10, 15])
        self.assertEqual(result["최대5분_구간_분"], [[0, 5], [5, 10]])
        self.assertIsNone(rs.gate_counts.venue_summary({"관객_수": 10, "90%_빠진_분": 30}))

    def test_fingerprint_follows_inputs(self):
        params = cp.egress.load_params(rs.DATA_DIR / "params.json")
        before = rs.fingerprint(params, "R1127")
        self.assertEqual(before, rs.fingerprint(params, "R1127"))
        params["scenarios"]["R1127"]["관객_수"] += 1
        self.assertNotEqual(before, rs.fingerprint(params, "R1127"))

    def test_saved_prediction_matches_current_inputs(self):
        """고정해 둔 예측이 있으면 지금 입력과 같은 지문이어야 함(입력을 고치고 예측을 다시 고정하지 않은 경우를 잡음)."""
        import json

        saved = rs.PREDICTIONS / "조용필.2026-11-26.json"
        if not saved.exists():
            self.skipTest("고정해 둔 예측 없음")
        old = json.loads(saved.read_text(encoding="utf-8"))
        self.assertEqual([c["입력_지문"] for c in old["조건"]], [c["입력_지문"] for c in self.prediction["조건"]])


if __name__ == "__main__":
    unittest.main()
