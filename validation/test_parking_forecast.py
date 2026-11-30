import csv
import io
import json
import sys
import unittest
from contextlib import redirect_stdout, redirect_stderr
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from validation import parking_forecast as pf, run_show


class ParkingTest(unittest.TestCase):
    def test_forecast_and_compare_with_frozen_inputs(self):
        show = "1128_조용필"
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            saved = base / f"{show}.json"
            saved.write_text(json.dumps({"회차": show, "공연": "조용필", "조건": []}))
            original = saved.read_bytes()

            def cli(*args):
                with patch.object(run_show, "PREDICTIONS", base), patch.object(
                    sys, "argv", ["run_show.py", show, *args]
                ), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                    run_show.main()

            cli("--predict-parking")
            extra = base / f"{show}.parking.json"
            before = extra.read_bytes()
            with self.assertRaises(SystemExit):
                cli("--predict-parking")
            self.assertEqual(before, extra.read_bytes())
            self.assertEqual(original, saved.read_bytes())
            forecast = json.loads(before)["출차_예측"]
            for row in forecast["조건"]:
                baseline, shifted = (row[m] for m in pf.METHODS)
                self.assertEqual([[a + 60, b + 60] for a, b in baseline["피크_구간_분"]], shifted["피크_구간_분"])
                self.assertEqual([0] * 12 + baseline["5분_출차대수"], shifted["5분_출차대수"])
            end = datetime.strptime(forecast["예정종료_KST"], pf.FMT)
            source = base / "minutes.csv"
            with source.open("w", newline="") as f:
                w = csv.writer(f)
                w.writerow(["시각_KST", "전체_출차대수"])
                for i in range(180):
                    w.writerow([(end + timedelta(minutes=i)).strftime(pf.FMT), int(i in (70, 75, 90))])
            with patch.object(pf, "replay", side_effect=AssertionError("예측 재계산")):
                cli("--parking-csv", str(source), "--out", str(base))
            with (base / "parking_compare.csv").open(encoding="utf-8-sig") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 1 + 2 * len(forecast["조건"]))
            self.assertEqual(rows[0]["예측방식"], forecast["기본모델"]["방법"])
            self.assertEqual(len(forecast["기본모델"]["5분출차_대"]), 36)
            baseline, adjusted = [r for r in rows if "R1127" in r["조건"] and "균등" in r["조건"]]
            self.assertEqual(baseline["관측_피크_KST"], "21:20~21:30 / 21:40~21:45")
            self.assertEqual(baseline["첫피크_예측빼기관측_분"], "-60")
            self.assertEqual(adjusted["첫피크_예측빼기관측_분"], "0")
            self.assertEqual(adjusted["동률포함_최소시차_분"], "0")
            source.write_text("시각_KST,전체_출차대수\n" + end.strftime(pf.FMT) + ",0\n")
            missing = pf.compare(forecast, source, end)
            self.assertTrue(all(row["관측상태"] == "미확인" and row["첫피크_예측빼기관측_분"] is None for row in missing))

    def test_peak_ranges_cross_midnight_and_zero(self):
        end = datetime(2026, 11, 28, 23, 55)
        self.assertEqual(pf.bands(end, pf.observed_ranges([2, 2, 0, 2])),
                         "23:55~00:05(+1일) / 00:10(+1일)~00:15(+1일)")
        self.assertEqual(pf.observed_ranges([0, 0]), [])
