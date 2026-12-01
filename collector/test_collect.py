"""수집기 기본 동작 시험. 실행: python3 -m unittest collector/test_collect.py"""

import csv
import json
import contextlib
import io
import os
import re
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import collect  # noqa: E402

HERE = Path(__file__).resolve().parent
SAMPLE = json.loads((HERE / "sample_response.json").read_text(encoding="utf-8"))
SCHEDULE = json.loads((HERE / "schedule.json").read_text(encoding="utf-8"))


class ToRowTest(unittest.TestCase):
    def test_sample_response(self):
        row = collect.to_row(SAMPLE, collect.now_kst())
        self.assertEqual(row["status"], "ok")
        self.assertEqual(row["area_cd"], "POI127")
        self.assertEqual(row["ppltn_min"], "6000")
        self.assertEqual(row["ppltn_max"], "6500")
        self.assertEqual(row["ppltn_time"], "2026-11-15 21:30")
        self.assertEqual(row["result_code"], "INFO-000")
        self.assertEqual(set(row), set(collect.CSV_FIELDS))

    def test_empty_response(self):
        row = collect.to_row({"RESULT": {"RESULT.CODE": "INFO-200"}}, collect.now_kst())
        self.assertEqual(row["status"], "empty")
        self.assertEqual(row["result_code"], "INFO-200")


class WindowTest(unittest.TestCase):
    def test_inside_window(self):
        w = collect.pick_window(SCHEDULE, collect.parse_kst("2026-11-20T21:00"))
        self.assertEqual(w["label"], "1120_로이킴")

    def test_early_trigger_is_accepted(self):
        w = collect.pick_window(SCHEDULE, collect.parse_kst("2026-11-22T16:42"))
        self.assertEqual(w["label"], "1122_로이킴")

    def test_after_midnight_still_inside(self):
        w = collect.pick_window(SCHEDULE, collect.parse_kst("2026-11-21T00:40"))
        self.assertEqual(w["label"], "1120_로이킴")

    def test_outside_window(self):
        self.assertIsNone(collect.pick_window(SCHEDULE, collect.parse_kst("2026-11-23T20:00")))
        self.assertIsNone(collect.pick_window(SCHEDULE, collect.parse_kst("2026-11-21T23:00")))

    def test_scheduled_miss_warns_without_failing(self):
        # 늦게 돈 예약 실행은 수집 실패가 아님(본 수집은 직접 실행): 실패 메일 대신 경고만 남김
        outside = collect.parse_kst("2026-11-30T02:00")
        with mock.patch.dict(os.environ, {"GITHUB_EVENT_NAME": "schedule", "SEOUL_API_KEY": "fixture"}), \
                mock.patch.object(sys, "argv", ["collect", "--schedule", str(HERE / "schedule.json")]), \
                mock.patch.object(collect, "now_kst", return_value=outside):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(collect.main(), 0)
            self.assertIn("::warning::", out.getvalue())

    def test_windows_fit_in_one_run(self):
        for w in collect.collection_segments(SCHEDULE):
            minutes = (w["end"] - w["start"]) / timedelta(minutes=1)
            self.assertLessEqual(minutes + collect.EARLY_START_MINUTES, collect.MAX_RUN_MINUTES, w["label"])

    def test_december_runs_by_hand_on_data_branch(self):
        # 심사 기간에는 main을 건드리지 않으려고 예약 없이 data 브랜치에서 손으로 실행한다.
        workflow = (HERE.parent / ".github/workflows/collect-population.yml").read_text()
        self.assertNotIn("cron:", workflow)
        self.assertIn("PUBLISH_BRANCH: ${{ github.ref_name }}", workflow)
        dec = [w for w in SCHEDULE["windows"] if w["label"][:2] in ("12", "01")]
        self.assertEqual(len(dec), 10)
        for event in dec:
            early, late = list(collect.collection_segments({"windows": [event]}))
            self.assertEqual(early["end"] - late["start"], timedelta(minutes=90))
            self.assertEqual(late["end"], collect.parse_kst(event["end"]))
            for when, seg in ((early["start"] - timedelta(minutes=20), "early"), (late["start"] + timedelta(minutes=95), "late")):
                with self.subTest(label=event["label"], seg=seg):
                    picked = collect.pick_window(SCHEDULE, when)
                    self.assertEqual((picked["label"], picked["segment"]), (event["label"], seg))
            self.assertIsNone(collect.pick_window(SCHEDULE, late["end"]))


class RunTest(unittest.TestCase):
    def setUp(self):
        env = mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "false"})
        env.start()
        self.addCleanup(env.stop)

    def test_run_writes_files_and_survives_errors(self):
        calls = {"n": 0}

        def fake_fetch(key, area):
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("HTTP 500 for secret-key")
            return SAMPLE

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(collect, "OUT_DIR", Path(tmp)), \
                mock.patch.object(collect, "ROOT", Path(tmp)), \
                mock.patch.object(collect, "fetch", side_effect=fake_fetch), \
                mock.patch.object(collect.time, "sleep"):
            # 시계를 호출마다 5초씩 앞으로 보내 몇 회만 돌게 합니다.
            start = collect.now_kst()
            ticks = iter(start + timedelta(seconds=5 * i) for i in range(1000))
            with mock.patch.object(collect, "now_kst", side_effect=lambda: next(ticks)):
                code = collect.run("secret-key", "올림픽공원", "t", start + timedelta(minutes=2), 120)
            self.assertEqual(code, 0)
            lines = (Path(tmp) / "t.csv").read_text(encoding="utf-8").splitlines()
            self.assertGreaterEqual(len(lines), 3)
            body = "\n".join(lines)
            self.assertIn("error: RuntimeError", body)
            self.assertNotIn("secret-key", body)
            self.assertTrue((Path(tmp) / "t.jsonl").exists())

    def test_empty_response_cannot_count_as_success(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(collect, "OUT_DIR", Path(tmp)), \
                mock.patch.object(collect, "ROOT", Path(tmp)), mock.patch.object(collect, "fetch", return_value={}), \
                mock.patch.object(collect.time, "sleep"):
            start = collect.now_kst()
            ticks = (start + timedelta(seconds=i) for i in range(300))
            with mock.patch.object(collect, "now_kst", side_effect=lambda: next(ticks)):
                self.assertEqual(collect.run("fixture", "올림픽공원", "test", start + timedelta(seconds=20), 5), 1)

    def test_overlap_keeps_latest_valid_observation_and_existing_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            parts = directory / "segments" / "show"
            parts.mkdir(parents=True)
            row = collect.to_row(SAMPLE, collect.now_kst())
            collect.append_csv(directory / "show.csv", {**row, "ppltn_time": "2026-11-27 21:00"})
            for name, received, value, status in [
                ("late", "22:00:00", "8500", "ok"), ("early", "21:59:00", "8000", "ok"),
                ("retry", "22:01:00", "", "empty"),
            ]:
                collect.append_csv(parts / f"{name}.csv", {**row, "ppltn_time": "2026-11-27 21:30",
                                   "fetched_at_kst": f"2026-11-27 {received}", "ppltn_max": value, "status": status})
            for _ in range(2):
                self.assertEqual(collect.merge_observations(directory, "show"), 2)
            with (directory / "show.csv").open() as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(rows[1]["ppltn_max"], "8500")


if __name__ == "__main__":
    unittest.main()
