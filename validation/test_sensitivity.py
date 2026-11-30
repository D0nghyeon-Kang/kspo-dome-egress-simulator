"""sensitivity.py 시험: 가정을 바꿔도 원본 입력은 그대로이고, 바꾼 방향대로 결과가 움직이는지. python3 -m unittest validation/test_sensitivity.py"""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compare_population as cp  # noqa: E402
import sensitivity as sv  # noqa: E402


class SensitivityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.params = cp.egress.load_params(sv.DATA_DIR / "params.json")
        cls.net = cp.egress.load_network(sv.DATA_DIR)
        cls.base = sv.measure(cls.params, cls.net, "J1127", sv.keep, {})

    def run_with(self, patch):
        return sv.measure(self.params, self.net, "J1127", patch, {})

    def test_inputs_untouched(self):
        params, widths = copy.deepcopy(self.params), [link.width_m for link in self.net.links]
        for _, _, variants in sv.VARIATIONS:
            for _, patch in variants:
                self.run_with(patch)
        self.assertEqual(params, self.params)
        self.assertEqual(widths, [link.width_m for link in self.net.links])

    def test_base_matches_plain_run(self):
        res, curve = cp.model_curve(sv.DATA_DIR, "J1127", sv.WALK_MIN, self.params)
        self.assertAlmostEqual(self.base["전원_퇴장_분"], res.finish_s / 60)
        self.assertAlmostEqual(self.base["공원_90%_분"], cp.time_to(curve, .9))

    def test_dwell_moves_only_the_park_curve(self):
        late = self.run_with(sv.dwell(10, 40))
        self.assertEqual(late["전원_퇴장_분"], self.base["전원_퇴장_분"])
        self.assertEqual(late["2-1문_비율"], self.base["2-1문_비율"])
        self.assertAlmostEqual(late["공원_50%_분"] - self.base["공원_50%_분"], 5, delta=0.2)

    def test_narrower_is_never_faster(self):
        for kind in (sv.floor_stair, sv.door):
            narrow, wide = self.run_with(sv.width(kind, 1.8)), self.run_with(sv.width(kind, 7.2))
            self.assertGreater(narrow["전원_퇴장_분"], self.base["전원_퇴장_분"])
            self.assertLessEqual(wide["전원_퇴장_분"], self.base["전원_퇴장_분"])

    def test_outside_weight_drives_gate_share(self):
        shares = [self.run_with(sv.jam("문밖_가중", w))["2-1문_비율"] for w in (0.0, 0.25, 1.0)]
        self.assertEqual(shares, sorted(shares))
        self.assertGreater(shares[-1] - shares[0], 0.2)

    def test_station_share_keeps_total(self):
        sc = copy.deepcopy(self.params["scenarios"]["J1127"])
        total = sum(d["비율"] for d in sc["정체_모델"]["목적지"])
        sv.station(45)(sc, None)
        self.assertEqual(sc["정체_모델"]["목적지"][0]["비율"], 45)
        self.assertAlmostEqual(sum(d["비율"] for d in sc["정체_모델"]["목적지"]), total)

    def test_table_has_a_row_per_variant(self):
        few = sv.VARIATIONS[:2]
        text = sv.table("조용필", "J1127", sv.run("J1127", [], few))
        rows = [line for line in text.split("### 전체 표")[1].splitlines() if line.startswith("| ")]
        self.assertEqual(len(rows), 1 + 1 + sum(len(v) for _, _, v in few))  # 머리줄 + 기본 + 바꾼 값


if __name__ == "__main__":
    unittest.main()
