"""외부 게이트 집계의 구간 경계와 예측 저장 → 현장 CSV 비교를 검증합니다."""
import csv
import io
import json
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from validation import gate_counts as gc
from validation import run_show


class GateCountsTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.field = self.root / "현장.csv"
        self.out = self.root / "results"
        self.saved = self.root / "predictions"
        self.show = "1122_로이킴"

    def observations(self, body, header="출구,구간시작_분,실측_인원"):
        self.field.write_text(header + "\n" + body, encoding="utf-8-sig")

    def run_cli(self, *args):
        with patch.object(run_show, "PREDICTIONS", self.saved), patch.object(sys, "argv", ["run_show.py", *args]), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            run_show.main()

    def test_boundary_and_last_partial_bin(self):
        gates = {"E-1": "2-1문", "E-2": "2-1문", "E-4": "2-2문"}
        # 스텝 59는 300초에 끝나므로 첫 구간, 스텝 60은 305초여서 다음 구간.
        res = SimpleNamespace(finish_s=305, door_out_by_step={"E-1": {59: 1.25, 60: 2}, "E-2": {59: 0.75}})
        self.assertEqual(gc.five_minute_counts(res, 5, gates), {"2-1문": [2, 2], "2-2문": [0, 0]})

    def test_kst_csv_crosses_midnight_and_matches_elapsed_minutes(self):
        self.observations("2-1문,2026-11-23 00:03,15\n", "출구,구간시작_KST,실측_인원")
        gates = {"2-1문"}
        end = datetime(2026, 11, 22, 23, 58)
        self.assertEqual(gc.read_observations(self.field, gates, end, self.show), {("2-1문", 5): 15})
        with self.assertRaisesRegex(ValueError, "실제 종료 시각"):
            gc.read_observations(self.field, gates, None, self.show)
        with self.assertRaisesRegex(ValueError, "구간은"):
            gc.read_observations(self.field, gates, end.replace(minute=56), self.show)

    def test_invalid_observations(self):
        for body, message in [("2-1문,0,3\n2-1문,0,4", "중복"), ("2-1문,2,3", "구간은"),
                              ("2-1문,0,-1", "정수"), ("2-1문,5,3.5", "정수"), ("2-1문,5,", "한 건도"),
                              ("없는문,0,4", "알 수 없는"), ("2-1문,5", "열 수")]:
            with self.subTest(body=body), self.assertRaisesRegex(ValueError, message):
                self.observations(body)
                gc.read_observations(self.field, {"2-1문"}, None, self.show)

    def test_partial_observations_and_errors_use_frozen_counts(self):
        self.observations("2-1문,0,3\n2-1문,5,\n2-1문,10,0\n2-1문,15,2\n1-1문,0,0")
        self.saved.mkdir()
        # 저장된 마지막 구간 이후의 양수 실측도 예측 0과 대조해야 합니다.
        frozen = {"회차": self.show, "공연": "로이킴", "고정_시각": "2026-11-21 10:00",
                  "조건": [{"이름": "시험", gc.PREDICTION_KEY: {"2-1문": [8.5, 120, 2.5], "1-1문": [0, 0, 0]}}]}
        (self.saved / (self.show + ".json")).write_text(json.dumps(frozen))
        with patch.object(run_show, "predict", side_effect=AssertionError("고정 예측만 사용")):
            self.run_cli(self.show, "--gate-csv", str(self.field), "--out", str(self.out))
        def read(name):
            with (self.out / name).open(encoding="utf-8-sig") as f:
                return list(csv.DictReader(f))
        detail = read("gate_compare.csv")
        summary = read("gate_summary.csv")
        self.assertEqual(len(detail), 4)
        self.assertEqual([(r["구간시작_분"], float(r["예측빼기실측_명"])) for r in detail if r["출구"] == "2-1문"],
                         [("0", 5.5), ("10", 2.5), ("15", -2)])
        row = next(r for r in summary if r["출구"] == "2-1문")
        self.assertEqual(row["관측_구간_수"], "3")
        self.assertAlmostEqual(float(row["평균절대오차_명"]), 10/3, places=3)
        self.assertEqual(float(row["평균오차_예측빼기실측_명"]), 2)
        self.assertEqual(row["예측_저장_구분"], "공연 전")

    def test_freeze_per_show_and_compare_all_conditions_without_population(self):
        self.run_cli(self.show, "--predict", "로이킴")
        snapshot = self.saved / (self.show + ".json")
        original = snapshot.read_bytes()
        pred = json.loads(original)
        self.assertEqual(pred["회차"], self.show)
        for condition in pred["조건"]:
            bins = condition[gc.PREDICTION_KEY]
            self.assertEqual(set(bins), {"2-1문", "2-2문", "2-3문", "1-1문", "1-2문", "1-3문"})
            self.assertAlmostEqual(sum(sum(v) for v in bins.values()), condition["관객_수"], places=4)
            for name in ("2-1문", "2-2문", "2-3문"):
                self.assertAlmostEqual(sum(bins[name]), condition["게이트별_인원"][name], delta=0.501)
        self.observations("2-1문,5,15")
        with patch.object(run_show, "POPULATION", self.root / "no_population"):
            self.run_cli(self.show, "--gate-csv", str(self.field), "--out", str(self.out))
        with (self.out / "gate_compare.csv").open(encoding="utf-8-sig") as f:
            self.assertEqual(len(list(csv.DictReader(f))), 4)
        with self.assertRaises(SystemExit):
            self.run_cli(self.show, "--predict", "로이킴")
        self.assertEqual(snapshot.read_bytes(), original)

    def test_legacy_snapshot_only_supports_population(self):
        # 문별 시계열이 없던 시점의 예측 파일도 인구 곡선은 검증할 수 있습니다.
        legacy = {"고정_시각": "2026-11-21 12:00", **run_show.predict("로이킴")}
        for c in legacy["조건"]:
            c.pop(gc.PREDICTION_KEY, None)
        self.saved.mkdir()
        path = self.saved / "로이킴.json"
        path.write_text(json.dumps(legacy))
        csv_path = run_show.POPULATION / "1122_로이킴.csv"
        args = (self.show, "--csv", str(csv_path), "--dry-run", "--out", str(self.out))
        with patch.object(run_show.cp, "write_outputs"):
            self.run_cli(*args)
        self.assertTrue((self.out / "run_show.json").exists())
        self.observations("2-1문,0,5")
        with self.assertRaises(SystemExit):
            self.run_cli(self.show, "--gate-csv", str(self.field), "--out", str(self.out))
        self.assertFalse((self.out / "gate_compare.csv").exists())

    def test_joint_comparison_reads_the_dated_snapshot(self):
        self.run_cli(self.show, "--predict", "로이킴")
        self.observations("2-1문,0,0")
        with patch.object(run_show.cp, "write_outputs"):
            self.run_cli(self.show, "--gate-csv", str(self.field), "--csv", str(run_show.POPULATION / "1122_로이킴.csv"),
                         "--dry-run", "--out", str(self.out))
        archived = json.loads((self.saved / (self.show + ".json")).read_text())
        population = json.loads((self.out / "run_show.json").read_text())
        self.assertEqual(population["예측_고정_시각"], archived["고정_시각"])
        with (self.out / "gate_summary.csv").open(encoding="utf-8-sig") as f:
            summaries = list(csv.DictReader(f))
        self.assertEqual([s["조건"] for s in summaries], [c["이름"] for c in archived["조건"]])
