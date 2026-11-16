"""수집기 기본 동작 시험. 실행: python3 -m unittest collector/test_collect.py"""

import json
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

    def test_windows_fit_in_one_run(self):
        for w in SCHEDULE["windows"]:
            minutes = (collect.parse_kst(w["end"]) - collect.parse_kst(w["start"])).total_seconds() / 60
            self.assertLessEqual(minutes, collect.MAX_RUN_MINUTES - 15, w["label"])


class RunTest(unittest.TestCase):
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
            self.assertIn("error: HTTP 500 for ***", body)
            self.assertNotIn("secret-key", body)
            self.assertTrue((Path(tmp) / "t.jsonl").exists())


if __name__ == "__main__":
    unittest.main()
