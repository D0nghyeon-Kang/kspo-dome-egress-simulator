import csv
import hashlib
import json
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from validation import compare_cho_weekend as compare


class WeekendValidationTest(unittest.TestCase):
    def test_same_second_parking_conflict_cannot_replace_or_bridge_samples(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory) / "concert"
            folder.mkdir()
            sources = []
            anchor = datetime(2026, 11, 29, 19, 10)
            for n, count in enumerate((2797, 2798, 2797)):
                name = f"{n}.parking.csv"
                body = (f"fetched_at_kst,parking_sum,status\n{anchor},{count},ok\n").encode()
                (folder / name).write_bytes(body)
                sha = hashlib.sha1(f"blob {len(body)}\0".encode() + body).hexdigest()
                sources.append({"local": name, "blob": sha})
            (folder / "sources.json").write_text(json.dumps(sources))
            _, stock, *_ = compare.observations(folder.parent, folder.name)
            self.assertIsNone(stock[anchor])
            stock.update({anchor + timedelta(minutes=i): 2800 for i in (-2, 2, 5, 10)})
            self.assertIsNone(compare.stock_curve(stock, anchor)[0]["순감소_대"])
            self.assertIsNone(compare.stock_curve(stock, anchor + timedelta(minutes=1))[0]["순감소_대"])
            self.assertEqual(compare.stock_curve(stock, anchor)[1]["순감소_대"], 0)

    def test_population_requires_centered_smoothing_and_entire_floor_window(self):
        end = datetime(2026, 11, 28, 20, 10)
        points = [
            (end + compare.FIVE * i, 0, 100, max(10, 100 - i * 10))
            for i in range(-1, 20)
        ]
        observed, missing = compare.population_outcome(points, end)
        self.assertEqual(missing, [])
        self.assertGreater(observed["crossings"][90], observed["crossings"][50])
        self.assertIsNone(compare.population_outcome(points[:-1], end)[0])
        self.assertIsNone(compare.population_outcome(points[:4] + points[5:], end)[0])

    def test_stock_interpolates_equal_windows_and_leaves_gaps_empty(self):
        end = datetime(2026, 11, 28, 20, 10)
        stock = {end + timedelta(minutes=i): 100 - 2 * i for i in (-1, 1, 3, 6)}
        rows = compare.stock_curve(stock, end)
        self.assertAlmostEqual(rows[0]["순감소_대"], 10)
        self.assertIsNone(rows[1]["순감소_대"])

    def test_both_dates_share_same_scoring_window_and_missing_is_unknown(self):
        with TemporaryDirectory() as folder:
            folder = Path(folder)
            for label, clock in [
                ("1128_조용필", "2026-11-28 20:10"),
                ("1129_조용필", "2026-11-29 19:10"),
            ]:
                with self.subTest(label=label):
                    origin = datetime.fromisoformat(clock)
                    path = folder / f"{label}.csv"
                    before = compare.analyze(label, folder, folder)
                    self.assertTrue(
                        all(
                            r["첫피크_예측빼기관측_분"] is None
                            for r in before["parking"]
                        )
                    )
                    with path.open("w", encoding="utf-8", newline="") as f:
                        w = csv.writer(f)
                        w.writerow(["시각_KST", "전체_출차대수"])
                        for m in range(180):
                            w.writerow(
                                [
                                    (origin + timedelta(minutes=m)).strftime(
                                        compare.FMT
                                    ),
                                    int(m in (80, 90)) * 10,
                                ]
                            )
                    scored = compare.analyze(label, folder, folder)
                    for row in scored["parking"]:
                        self.assertEqual(row["관측_분"], 180)
                        self.assertEqual(
                            row["관측피크_KST"],
                            compare.pf.bands(origin, [[80, 85], [90, 95]]),
                        )
                    official = next(
                        r
                        for r in scored["parking"]
                        if r["조건"] == "보정(R1127) · 균등"
                        and r["방식"] == "60분보정"
                        and r["예측종료기준"] == compare.OFFICIAL
                    )
                    self.assertEqual(official["첫피크_예측빼기관측_분"], -10)
                    if label.startswith("1129"):
                        later = next(
                            r
                            for r in scored["parking"]
                            if r["조건"] == "유사 공연 5분 사전 곡선"
                        )
                        self.assertEqual(later["첫피크_예측빼기관측_분"], 5)
