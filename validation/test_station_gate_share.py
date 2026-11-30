import unittest

from validation import station_gate_share as model


def show(day, tour, ratio):
    return {"날짜": day, "투어ID": tour, "두수단중역비중": ratio, "요일번호": 4, "관객층": "그 밖"}


class StationGateShareTest(unittest.TestCase):
    def test_one_vote_per_tour(self):
        a = show("2025-01-01", "A", 0.9)
        b = show("2025-01-03", "B", 0.3)
        self.assertAlmostEqual(model.reference_profile([a, a, b], 4, "그 밖"), 0.6)

    def test_validation_excludes_same_tour_and_unfinished_windows(self):
        held = show("2025-02-05", "A", 0.5)
        good = show("2025-02-03", "B", 0.3)
        pool = [good, show("2025-01-20", "A", 0.8), show("2025-02-04", "C", 0.9), held]
        self.assertEqual(model.earlier_other_tours(pool, held), [good])
        self.assertEqual(model.history_weight([good], 0.5), 0.5)

    def test_dated_profile_preserves_other_modes(self):
        bundle = {"periods": [{"from": "2025-01-03", "profiles": {"미지정": [0.5] * 7},
                               "count": 1, "tours": 1, "last": "2025-01-01"}]}
        self.assertIsNone(model.lookup(bundle, "2025-01-02", "미지정"))
        estimate = model.lookup(bundle, "2025-01-03", "미지정")
        base = [{"이름": name, "비율": n} for name, n in [(model.STATION, 60), (model.CAR, 18), ("기타", 22)]]
        self.assertEqual([d["비율"] for d in model.apply_profile(base, estimate)], [39, 39, 22])
        self.assertEqual(base[0]["비율"], 60)
