"""전체 항목 수집기 시험. 실행: python3 -m unittest collector/test_collect_citydata.py"""

import gzip
import json
import os
import re
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import collect  # noqa: E402
import collect_citydata as cc  # noqa: E402

HERE = Path(__file__).resolve().parent
SAMPLE = json.loads((HERE / "sample_citydata.json").read_text(encoding="utf-8"))  # 공개 시험 키로 받은 응답을 줄인 것(광화문·덕수궁)
SCHEDULE = json.loads((HERE / "schedule.json").read_text(encoding="utf-8"))
WORKFLOW = (HERE.parent / ".github/workflows/collect-citydata.yml").read_text(encoding="utf-8")
CITY = SAMPLE["CITYDATA"]


class ToRowTest(unittest.TestCase):
    def test_sample_response(self):
        row = cc.to_row(SAMPLE, collect.now_kst())
        people, sub, bus = CITY["LIVE_PPLTN_STTS"][0], CITY["LIVE_SUB_PPLTN"], CITY["LIVE_BUS_PPLTN"]
        self.assertEqual(row["status"], "ok")
        self.assertEqual((row["ppltn_time"], row["ppltn_min"], row["rate_50"]), (people["PPLTN_TIME"], people["AREA_PPLTN_MIN"], people["PPLTN_RATE_50"]))
        self.assertEqual(row["sub_on_5_min"], sub["SUB_5WTHN_GTON_PPLTN_MIN"])
        self.assertEqual(row["sub_off_30_max"], sub["SUB_30WTHN_GTOFF_PPLTN_MAX"])
        self.assertEqual(row["sub_on_acml_max"], sub["SUB_ACML_GTON_PPLTN_MAX"])
        self.assertEqual((row["sub_stn_cnt"], row["bus_on_10_min"]), (sub["SUB_STN_CNT"], bus["BUS_10WTHN_GTON_PPLTN_MIN"]))
        live = [p for p in CITY["PRK_STTS"] if p["CUR_PRK_YN"] == "Y"]
        self.assertGreater(len(live), 0)
        self.assertLess(len(live), len(CITY["PRK_STTS"]))  # 실시간이 아닌 주차장은 더하지 않음
        self.assertEqual((row["prk_lots"], row["prk_current"]), (len(live), sum(int(p["CUR_PRK_CNT"]) for p in live)))
        self.assertEqual(row["bike_parked"], sum(int(b["SBIKE_PARKING_CNT"]) for b in CITY["SBIKE_STTS"]))
        self.assertEqual(row["road_spd"], CITY["ROAD_TRAFFIC_STTS"]["AVG_ROAD_DATA"]["ROAD_TRAFFIC_SPD"])
        self.assertEqual(row["temp"], CITY["WEATHER_STTS"][0]["TEMP"])
        self.assertEqual(set(row), set(cc.SUMMARY_FIELDS))

    def test_population_columns_match_population_collector(self):
        # 인구 열 이름이 collect.py와 같아야 검증 코드와 병합 규칙(publish.merge_observations)이 그대로 읽음
        self.assertTrue(set(collect.CSV_FIELDS) <= set(cc.SUMMARY_FIELDS))
        self.assertEqual(cc.SUMMARY_FIELDS[-2:], ["result_code", "status"])

    def test_empty_or_partial_response(self):
        self.assertEqual(cc.to_row({}, collect.now_kst())["status"], "empty")
        partial = {"CITYDATA": {"LIVE_SUB_PPLTN": CITY["LIVE_SUB_PPLTN"], "PRK_STTS": None, "ROAD_TRAFFIC_STTS": []}}
        row = cc.to_row(partial, collect.now_kst())
        self.assertEqual((row["status"], row["sub_on_5_min"], row["prk_lots"]), ("empty", CITY["LIVE_SUB_PPLTN"]["SUB_5WTHN_GTON_PPLTN_MIN"], ""))


class TrimTest(unittest.TestCase):
    def test_keeps_only_listed_sections_and_columns(self):
        full = {"CITYDATA": {**CITY, "EVENT_STTS": [{"EVENT_NM": "x" * 500}], "CHARGER_STTS": [{"STAT_NM": "y"}]}}
        small = cc.trim(full)
        self.assertEqual(set(small) - {"AREA_NM", "AREA_CD"}, {k for k in cc.KEEP if CITY.get(k) not in (None, [], {})})
        self.assertNotIn("FCST_PPLTN", small["LIVE_PPLTN_STTS"][0])
        self.assertEqual(set(small["PRK_STTS"][0]), set(cc.KEEP["PRK_STTS"]))
        self.assertEqual(small["LIVE_SUB_PPLTN"], CITY["LIVE_SUB_PPLTN"])
        self.assertLess(len(json.dumps(small, ensure_ascii=False)), len(json.dumps(full, ensure_ascii=False)))


class WindowTest(unittest.TestCase):
    def setUp(self):
        self.narrow = cc.narrowed(SCHEDULE, "조용필", 60)

    def test_only_cho_and_extended_end(self):
        self.assertEqual([w["label"] for w in self.narrow["windows"]], ["1127_조용필", "1128_조용필", "1129_조용필"])
        late = collect.parse_kst("2026-11-28T00:30")  # 인구 수집 시간표는 끝난 시각, 이 수집기는 아직 도는 시각
        self.assertIsNone(collect.pick_window(SCHEDULE, late))
        picked = collect.pick_window(self.narrow, late)
        self.assertEqual((picked["label"], picked["segment"]), ("1127_조용필", "late"))
        self.assertEqual(picked["end"], collect.parse_kst("2026-11-28T01:00"))

    def test_every_cron_lands_in_a_window_and_fits_one_run(self):
        crons = re.findall(r'cron: "(\d+) (\d+) (\d+) (\d+) \*"', WORKFLOW)
        self.assertEqual(len(crons), 12)
        for minute, hour, day, month in crons:
            fired = datetime(2026, int(month), int(day), int(hour), int(minute), tzinfo=collect.KST) + timedelta(hours=9)  # UTC → KST
            for delay in (0, 25):  # 예약이 25분 늦게 돌아도 같은 공연의 구간을 고름
                picked = collect.pick_window(self.narrow, fired + timedelta(minutes=delay))
                self.assertIsNotNone(picked, f"{fired:%m/%d %H:%M} +{delay}분")
                self.assertEqual(picked["label"][:4], f"{fired:%m%d}")
                self.assertLessEqual((picked["end"] - fired).total_seconds() / 60, collect.MAX_RUN_MINUTES)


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

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(cc, "OUT_DIR", Path(tmp) / "out"), \
                mock.patch.object(cc, "ROOT", Path(tmp)), mock.patch.object(cc, "fetch", side_effect=fake_fetch), \
                mock.patch.object(cc.time, "sleep"):
            start = collect.now_kst()
            ticks = iter(start + timedelta(seconds=5 * i) for i in range(1000))
            with mock.patch.object(collect, "now_kst", side_effect=lambda: next(ticks)):
                code = cc.run("secret-key", "올림픽공원", "t", start + timedelta(minutes=2), 120, full_dir=Path(tmp) / "full")
            self.assertEqual(code, 0)
            body = (Path(tmp) / "out/t.csv").read_text(encoding="utf-8")
            self.assertGreaterEqual(len(body.splitlines()), 3)
            self.assertIn("error: RuntimeError", body)
            self.assertNotIn("secret-key", body)
            kept = [json.loads(line) for line in (Path(tmp) / "out/t.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertTrue(kept and "LIVE_SUB_PPLTN" in kept[0]["response"] and "EVENT_STTS" not in kept[0]["response"])
            full = list((Path(tmp) / "full").glob("t-manual-*.jsonl.gz"))
            self.assertEqual(len(full), 1)
            with gzip.open(full[0], "rt", encoding="utf-8") as f:
                self.assertIn("CITYDATA", json.loads(f.readline())["response"])

    def test_empty_response_cannot_count_as_success(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(cc, "OUT_DIR", Path(tmp)), mock.patch.object(cc, "ROOT", Path(tmp)), \
                mock.patch.object(cc, "fetch", return_value={}), mock.patch.object(cc.time, "sleep"):
            start = collect.now_kst()
            ticks = (start + timedelta(seconds=i) for i in range(300))
            with mock.patch.object(collect, "now_kst", side_effect=lambda: next(ticks)):
                self.assertEqual(cc.run("fixture", "올림픽공원", "test", start + timedelta(seconds=20), 5), 1)


if __name__ == "__main__":
    unittest.main()
