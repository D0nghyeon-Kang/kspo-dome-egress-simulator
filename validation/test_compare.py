"""비교 코드 시험. 실행: python3 -m unittest validation/test_compare.py -v

실제 공연 데이터가 없으므로, 계산 곡선으로 '가짜 실측'(5분 간격, 500명 단위 범위)을 만들어
비교 코드가 같은 답을 돌려주는지 확인합니다. 이 가짜 데이터는 시험에만 쓰고 결과로 쓰지 않습니다.
"""

import csv
import json
import sys
import tempfile
import unittest
from unittest import mock
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compare_population as cp  # noqa: E402

DATA = Path(__file__).resolve().parent.parent / "data" / "processed" / "real"
END = datetime(2026, 11, 20, 22, 40)


def fake_population(path: Path, walk_min=5.0, other_visitors=3000, shift_min=0.0, second_show=0, second_end_min=60):
    """계산 곡선대로 관객이 빠지는 가짜 실측 CSV. shift_min만큼 실제가 더 늦게 빠지게 할 수 있음.
    second_show: 같은 공원의 다른 공연 관객 수. 종료 second_end_min분 뒤부터 15분에 걸쳐 빠짐."""
    res, curve = cp.model_curve(DATA, "S0", walk_min)
    audience = res.total_people
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["ppltn_time", "ppltn_min", "ppltn_max", "status"])
        w.writeheader()
        for k in range(-6, 19):  # 종료 30분 전 ~ 90분 후, 5분 간격
            t = END + timedelta(minutes=5 * k)
            left = audience * (1 - cp.model_frac_at(curve, 5 * k - shift_min)) if k >= 0 else audience
            other = second_show * min(1.0, max(0.0, 1 - (5 * k - second_end_min) / 15))
            pop = other_visitors + left + other
            lo = int(pop // 500 * 500)
            w.writerow({"ppltn_time": t.strftime(cp.TIME_FMT), "ppltn_min": lo, "ppltn_max": lo + 500, "status": "ok"})


class CompareTest(unittest.TestCase):
    def test_profile_scores_only_compare_adjacent_five_minute_bins(self):
        from departure_profiles import scores, winner
        observed = [(0,0,100), (5,.25,75), (15,.8,20), (20,1,0), (65,1,0)]
        curves = {"uniform":[(0,0), (20,1)], "centered":[(m,f) for m,f,_ in observed]}
        rows, errors = scores(observed, curves, 60)
        self.assertEqual(len(rows), 4)
        self.assertAlmostEqual(errors["uniform"]["mae_pp"], 1.25)
        self.assertAlmostEqual(errors["uniform"]["interval_mae_pp"], 2.5)
        self.assertEqual(winner(errors), "centered")
        self.assertEqual(winner(dict.fromkeys(curves, {"mae_pp": 0})), "tie")

    def test_show_uses_roykim_preset(self):
        with mock.patch.object(sys, "argv", ["compare", "--show", "1121_로이킴", "--data", str(DATA)]), \
                mock.patch.object(cp, "write_outputs") as write:
            cp.main()
        summary = write.call_args.args[0]
        self.assertEqual((summary["시나리오"], summary["출발_범위_분"]), ("R1120", [0, 38]))
        self.assertEqual(summary["계산"]["관객_수"], 8000)
        self.assertAlmostEqual(summary["계산"]["90%_빠진_분"], 40.6, delta=0.4)  # 플로어·예매 1F 좌석 배치 반영 전에는 40.7

    def test_excluded_show_supersedes_previous_report(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            for filename in ("compare.csv", "compare.png"):
                (out / filename).touch()
            with mock.patch.object(sys, "argv", ["compare", "--show", "1120_로이킴", "--out", d]):
                cp.main()
            self.assertEqual([p.name for p in out.iterdir()], ["summary.json"])
            self.assertEqual(json.loads((out / "summary.json").read_text())["검증_상태"], "제외")

    def run_compare(self, **kw):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "fake.csv"
            fake_population(p, **{k: v for k, v in kw.items() if k != "cutoff"})
            pts = cp.read_population(p)
            return cp.compare(pts, END, False, DATA, "S0", 5.0, 90, kw.get("cutoff"))[0], pts

    def test_same_curve_gives_small_difference(self):
        s, _ = self.run_compare()
        self.assertLessEqual(abs(s["차이"]["90%_시각_차이_분(계산−실측)"]), 5)  # 5분 간격·500명 단위 오차 안
        self.assertAlmostEqual(s["차이"]["빠진_인원_비율(실측÷관객)"], 1.0, delta=0.06)

    def test_slower_reality_is_detected(self):
        s, _ = self.run_compare(shift_min=10)
        self.assertLess(s["차이"]["90%_시각_차이_분(계산−실측)"], -5)  # 계산이 실측보다 빠름

    def test_second_show_after_end_is_cut_off(self):
        # 1시간 뒤 끝나는 다른 공연(3,000명)이 섞이면 빠진 인원이 부풀고 90% 시각이 늦어짐 → 그 종료 시각에서 자르면 원래대로
        mixed, _ = self.run_compare(second_show=3000, second_end_min=60)
        self.assertGreater(mixed["차이"]["빠진_인원_비율(실측÷관객)"], 1.15)
        cut, _ = self.run_compare(second_show=3000, second_end_min=60, cutoff=END + timedelta(minutes=60))
        self.assertAlmostEqual(cut["차이"]["빠진_인원_비율(실측÷관객)"], 1.0, delta=0.06)
        self.assertLessEqual(abs(cut["차이"]["90%_시각_차이_분(계산−실측)"]), 5)

    def test_end_time_estimate(self):
        _, pts = self.run_compare()
        est = cp.estimate_end(pts)
        self.assertLessEqual(abs((est - END).total_seconds()) / 60, 10)

    def test_duplicate_and_error_rows_are_dropped(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.csv"
            p.write_text(
                "ppltn_time,ppltn_min,ppltn_max,status\n"
                "2026-11-20 22:40,8000,8500,ok\n2026-11-20 22:40,8000,8500,ok\n"
                "2026-11-20 22:45,,,error\n2026-11-20 22:50,7000,7500,ok\n",
                encoding="utf-8",
            )
            self.assertEqual(len(cp.read_population(p)), 2)


if __name__ == "__main__":
    unittest.main()
