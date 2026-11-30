"""Regression checks for day-before maps and the paired layout comparison."""

import unittest
from datetime import date, datetime
from pathlib import Path

import numpy as np

from validation import evaluate_unseen_hourly as hourly
from validation import ticket_layouts as seats
from validation import venue_plan
from validation.compare_population import egress


class TicketLayoutsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.layouts = seats.read_catalog()

    def test_sale_date_and_concert_binding(self):
        day = date(2025, 5, 9)
        layout = seats.available(self.layouts, "4966", day)
        self.assertIsNotNone(layout)
        self.assertNotIn(19, layout.lower)
        self.assertEqual(layout.mode, "스탠딩")
        self.assertIsNone(seats.available(self.layouts, "4966", date(2025, 12, 19)))
        self.assertIsNone(seats.available(self.layouts, "4966", layout.published))
        self.assertIsNotNone(seats.available(self.layouts, "5047", date(2025, 12, 19)))

    def test_ticket_map_sources_and_dates(self):
        import csv

        with seats.CATALOG.open(encoding="utf-8-sig") as stream:
            for record in csv.DictReader(stream):
                with self.subTest(layout=record["배치ID"]):
                    self.assertRegex(record["원본SHA256"], r"^[a-f0-9]{64}$")
                    self.assertTrue(record["예매공지"].startswith("https://"))
                    if record["원본이미지"]:
                        self.assertTrue(record["원본이미지"].startswith("https://"))
                    else:
                        self.assertTrue((seats.CATALOG.parent / record["좌석도파일"]).is_file())
        for day, layout in seats.by_day(self.layouts).items():
            self.assertLess(layout.published, day)
            self.assertEqual(layout.distance(layout), 0.0)

    def test_unknown_map_or_one_layout_keeps_hourly_baseline(self):
        days = [date(2025, 1, k) for k in range(1, 18)]
        evening = {d: list(range(i * 7, i * 7 + 7)) for i, d in enumerate(days)}
        labels = {days[-2]: "A", days[-1]: "B"}
        rows = [{"KSPO_사전시작시각": "18:00", "주변행사수_전날공지": 0}] * (
            7 * len(days)
        )
        population = np.arange(len(rows), dtype=float)
        population[evening[days[-1]]] += 100
        args = (
            set(days),
            date(2025, 2, 1),
            [18],
            0,
            labels,
            evening,
            rows,
            population,
        )
        base = hourly.comparable_concerts(*args)
        for dist in ({}, {days[-1]: 1}, {days[-2]: 0, days[-1]: 0}):
            np.testing.assert_array_equal(
                base, hourly.comparable_concerts(*args, layout_distances=dist)
            )
        self.assertFalse(
            np.array_equal(
                base,
                hourly.comparable_concerts(
                    *args, layout_distances={days[-2]: 1, days[-1]: 0}
                ),
            )
        )

    def test_other_show_filters_and_missing_park_map(self):
        archive = self.layouts
        dates = [datetime(2025, 5, 9), datetime(2025, 12, 19), datetime(2025, 12, 31)]
        pool = [{"start": d} for d in dates]
        self.assertEqual(seats.select_park_donors(pool, archive, None), pool)
        selected = seats.select_park_donors(pool, archive, archive["5047"])
        self.assertEqual(selected, pool[1:])

    def test_archived_venue_spec_preserves_floor_budget_and_closed_sectors(self):
        data = Path(__file__).resolve().parents[1] / "data/processed/real"
        net = egress.load_network(data)
        params = egress.load_params(data / "params.json")
        spec = {
            "공연명": "시험",
            "예매배치ID": "4966",
            "예정종료_KST": "2025-05-09 21:00",
            "예상관객_명": 10000,
            "플로어_예상인원": 1800,
        }
        _, scenario, _ = venue_plan.layout(spec, net, params)
        populated = egress.show_layout(net, scenario, params).zones
        self.assertAlmostEqual(sum(populated.values()), 10000)
        self.assertAlmostEqual(
            sum(n for z, n in populated.items() if z.startswith("Z1-")), 1800
        )
        self.assertFalse(any(n for z, n in populated.items() if "-S19-" in z))
        with self.assertRaises(ValueError):
            venue_plan.layout(spec | {"판매좌석": {"S19": 5}}, net, params)
        with self.assertRaises(ValueError):
            venue_plan.layout(spec | {"플로어_예상인원": 11000}, net, params)
