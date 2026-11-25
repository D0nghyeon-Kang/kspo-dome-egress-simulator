"""손계산 시험 T1~T4 (설계서 8장). 실행: python3 -m unittest model/test_egress.py -v"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import egress  # noqa: E402
from egress import Link, Network  # noqa: E402

DATA = Path(__file__).resolve().parent.parent / "data" / "processed" / "sample"
P = egress.load_params(None)
SAME_TIME = {"동시_출발": True}
DOOR_RATE = 1.3 * (2.35 - 0.3)  # 문 1개 초당 통과 인원 ≈ 2.665


class HandCalcTest(unittest.TestCase):
    def test_T1_one_door_100_people(self):
        """문 1개(2.35m)에 100명 → 통과에 약 100 ÷ 2.665 ≈ 37.5초."""
        net = Network({"Z": 100}, [Link("Z", "OUT", 1, 2.35, "문")])
        res = egress.simulate(net, P, SAME_TIME)
        expected = 100 / DOOR_RATE
        # 5초 단위 계산 + 문 지나는 시간(1스텝) 만큼 차이 허용
        self.assertAlmostEqual(res.finish_s, expected, delta=10)
        self.assertAlmostEqual(res.door_counts["Z"], 100, places=6)

    def test_T2_two_doors_halve_the_time(self):
        """같은 문 2개를 나란히 → 통과 시간이 T1의 절반."""
        one = egress.simulate(Network({"Z": 400}, [Link("Z", "OUT", 1, 2.35, "문")]), P, SAME_TIME)
        two = egress.simulate(
            Network({"Z": 400}, [Link("Z", "OUT", 1, 2.35 * 2 - 0.3, "문")]),  # 유효 폭 2배
            P,
            SAME_TIME,
        )
        self.assertAlmostEqual(two.finish_s / one.finish_s, 0.5, delta=0.06)

    def test_T3_narrow_door_controls(self):
        """넓은 복도 뒤 좁은 문 → 좁은 문의 통과 인원이 전체를 정함."""
        net = Network(
            {"Z": 500},
            [Link("Z", "C", 10, 6.0, "평지"), Link("C", "OUT", 1, 2.35, "문")],
        )
        res = egress.simulate(net, P, SAME_TIME)
        door_only = 500 / DOOR_RATE
        self.assertAlmostEqual(res.finish_s, door_only, delta=25)
        self.assertGreater(res.max_queue["C→OUT"], 300)  # 줄은 문 앞에 생김
        # 동시 출발이라 첫 선에도 처음엔 500명이 서지만, 가장 오래 기다리는 곳은 문이어야 함
        self.assertGreater(res.max_wait_s["C→OUT"], res.max_wait_s["Z→C"])

    def test_T4_whole_venue_at_least_ten_minutes(self):
        """14,300명, 외부 문 9곳, 동시 출발 → 문만 따져도 최소 약 596초(10분)."""
        net = egress.load_network(DATA)
        self.assertAlmostEqual(sum(net.zones.values()), 14300)
        res = egress.simulate(net, P, SAME_TIME)
        lower_bound = 14300 / (9 * DOOR_RATE)
        self.assertGreaterEqual(res.finish_s, lower_bound - 5)
        self.assertAlmostEqual(sum(res.door_counts.values()), 14300, delta=1e-3)


class BehaviourTest(unittest.TestCase):
    def test_departure_profiles_and_partial_last_minute(self):
        self.assertEqual(egress.departure_weights(4, "centered"), [0.5, 1.5, 1.5, 0.5])
        for n in (1, 5, 456):
            weights = egress.departure_weights(n, "centered")
            self.assertAlmostEqual(sum(weights), n)
            self.assertTrue(all(abs(a-b) < 1e-10 for a, b in zip(weights, reversed(weights))))
        net = Network({"Z": 100}, [Link("Z", "OUT", 1, 100, "문")])
        for shape in ("uniform", "centered"):
            res = egress.simulate(net, P, {"premove_min": [0, 1/3], "premove_profile": shape})
            self.assertEqual(res.finish_s, 25)
            self.assertAlmostEqual(sum(res.door_counts.values()), 100)
            self.assertEqual(res.timeline[0]["통과_인원"], 100)
            self.assertEqual(res.timeline[0]["분"], 1)
        with self.assertRaises(ValueError):
            egress.simulate(net, P, {"premove_profile": "unknown"})
        with self.assertRaises(ValueError):
            egress.simulate(net, P, {"premove_min": [5, 2]})

    def test_only_people_left_after_service_are_queued(self):
        net = Network({"Z": 1}, [Link("Z", "OUT", 1, 2.35, "문")])
        res = egress.simulate(net, P, SAME_TIME)
        self.assertEqual(res.max_queue, {})
        self.assertEqual(egress.summarize(res, P, "test", SAME_TIME)["병목_상위5"], [])

    def test_exact_attendance_and_invalid_zero(self):
        net = Network({"Z": 8500}, [Link("Z", "OUT", 1, 2.35, "문")])
        self.assertEqual(egress.simulate(net, P, {"관객_수": 8041}).total_people, 8041)
        with self.assertRaisesRegex(ValueError, "1명 이상의 정수"):
            egress.simulate(net, P, {"관객_수": 0})

    def test_show_layout_floor_and_fixed_sections(self):
        """구역_인원·플로어로 정한 인원을 먼저 채우고 나머지를 남은 좌석에 비례 배분."""
        net = Network(
            {"Z2-S01-A": 60, "Z2-S01-B": 40, "Z3-S30-C": 300, "Z3-S31-C": 100, "Z3-BOX-C": 50},
            [Link("Z2-S01-A", "G", 1, 2.4, "평지"), Link("Z2-S01-B", "G", 1, 2.4, "평지"), Link("Z3-S30-C", "G", 1, 2.4, "평지"),
             Link("Z3-S31-C", "G", 1, 2.4, "평지"), Link("Z3-BOX-C", "G", 1, 2.4, "평지"), Link("FL", "G", 1, 4.8, "계단"),
             Link("G", "OUT", 1, 2.35, "문")],
        )
        sc = {"제외_구역": ["BOX"], "구역_인원": {"S01": 50}, "플로어": {"F1": {"좌석": 150, "출구": "FL"}}, "관객_수": 400}
        zones = egress.show_layout(net, sc).zones
        self.assertAlmostEqual(zones["Z2-S01-A"], 30)   # 50명을 좌석 비율 60:40으로
        self.assertAlmostEqual(zones["Z2-S01-B"], 20)
        self.assertAlmostEqual(zones["Z1-F1-FL"], 150)
        self.assertAlmostEqual(zones["Z3-S30-C"], 150)  # 나머지 200명을 300:100으로
        self.assertAlmostEqual(zones["Z3-S31-C"], 50)
        self.assertEqual(zones["Z3-BOX-C"], 0)
        res = egress.simulate(net, P, sc)
        self.assertAlmostEqual(res.total_people, 400)
        self.assertAlmostEqual(sum(res.door_counts.values()), 400)
        self.assertEqual(len(net.links), 7)  # 원래 입력은 그대로
        # 관객 수가 정한 인원(200명)보다 적으면 정한 인원을 같은 비율로 줄이고 나머지는 0
        small = egress.show_layout(net, {**sc, "관객_수": 100}).zones
        self.assertAlmostEqual(small["Z1-F1-FL"], 75)
        self.assertEqual(small["Z3-S30-C"], 0)
        # 플로어 블록도 제외_구역으로 뺄 수 있음
        self.assertNotIn("Z1-F1-FL", egress.show_layout(net, {**sc, "제외_구역": ["BOX", "F1"]}).zones)
        with self.assertRaisesRegex(ValueError, "연결망에 없습니다"):
            egress.show_layout(net, {"플로어": {"F1": {"좌석": 1, "출구": "없는점"}}})
        with self.assertRaisesRegex(ValueError, "좌석 자료에 없습니다"):
            egress.show_layout(net, {"구역_인원": {"S99": 1}})

    def test_floor_is_a_space_not_a_point(self):
        """플로어 블록은 칸으로 나뉘고, 칸마다 자기 위치에서 둘레 출구까지의 거리로 나갈 길이 정해짐."""
        net = Network({"Z2-S01-A": 10}, [Link("Z2-S01-A", "W", 1, 2.4, "평지"), Link("W", "OUT", 5, 2.35, "문"), Link("E", "OUT", 5, 2.35, "문")])
        params = {**P, "floor_exits": {"W": [-10.0, 0.0], "E": [10.0, 0.0]}, "floor_tunnel_m": 2.0}
        sc = {"플로어": {"F1": {"좌석": 90, "위치": [0.0, 0.0], "크기": [12.0, 6.0]}}}
        laid = egress.show_layout(net, sc, params)
        cells = {z: n for z, n in laid.zones.items() if z.startswith("Z1-F1-FX")}
        self.assertEqual(len(cells), egress.FLOOR_GRID ** 2)
        self.assertAlmostEqual(sum(cells.values()), 90)
        west = next(l for l in laid.links if l.a == "Z1-F1-FX00" and l.b == "W")
        self.assertAlmostEqual(west.length_m, ((-10 + 4) ** 2 + 2 ** 2) ** .5 + 2.0)  # 서쪽 칸 중심 (-4, -2)에서 서쪽 출구까지 + 통로
        res = egress.simulate(net, params, {**sc, "동시_출발": True})
        self.assertAlmostEqual(res.door_counts["W"], 10 + 45)  # 서쪽 칸 30 + 가운데 칸 30의 절반 + 2층 10
        self.assertAlmostEqual(res.door_counts["E"], 45)
        only_east = egress.simulate(net, params, {**sc, "플로어_출구": ["E"], "동시_출발": True})
        self.assertAlmostEqual(only_east.door_counts["E"], 90)

    def test_closed_door_is_not_used(self):
        params = egress.load_params(DATA / "params.json")
        res = egress.simulate(egress.load_network(DATA), params, params["scenarios"]["S1"])
        for door in ("E-1", "E-2", "E-3"):
            self.assertNotIn(door, res.door_counts)
        self.assertAlmostEqual(sum(res.door_counts.values()), 14300, delta=1e-3)

    def test_sold_out_zone_with_zero_people(self):
        net = Network({"A": 100, "B": 0}, [Link("A", "OUT", 1, 2.35, "문"), Link("B", "OUT", 1, 2.35, "문")])
        res = egress.simulate(net, P, SAME_TIME)
        self.assertAlmostEqual(sum(res.door_counts.values()), 100)

    def test_door_width_scenario_scales_door_bottleneck(self):
        """문_폭_m: 문 폭을 줄이면 문이 병목인 퇴장이 그만큼 느려짐 (유효 폭 비율)."""
        net = Network({"Z": 1000}, [Link("Z", "OUT", 1, 2.35, "문")])
        wide = egress.simulate(net, P, SAME_TIME)
        narrow = egress.simulate(net, P, {**SAME_TIME, "문_폭_m": 1.8})
        self.assertAlmostEqual(narrow.finish_s / wide.finish_s, (2.35 - 0.3) / (1.8 - 0.3), delta=0.05)
        self.assertEqual(net.links[0].width_m, 2.35)  # 원래 입력은 그대로

    def test_door_flow_scenario(self):
        """문_통과량: 문이 병목이면 퇴장 시간이 통과량에 반비례."""
        net = Network({"Z": 1000}, [Link("Z", "OUT", 1, 2.35, "문")])
        base = egress.simulate(net, P, SAME_TIME)
        slow = egress.simulate(net, P, {**SAME_TIME, "문_통과량": 0.92})
        self.assertAlmostEqual(slow.finish_s / base.finish_s, 1.3 / 0.92, delta=0.05)

    def test_unreachable_zone_is_reported(self):
        net = Network({"A": 10}, [Link("A", "E-1", 1, 2.35, "평지"), Link("E-1", "OUT", 1, 2.35, "문")])
        with self.assertRaises(ValueError):
            egress.simulate(net, P, {"닫는_문": ["E-1"]})

    def test_zone_gate_assignment(self):
        """구역_게이트: 배정된 구역은 가까운 게이트가 아니어도 배정 게이트로만 나감. 따름 비율 0이면 배정 없음과 같음."""
        # Z는 G-1까지 10m, G-2까지 50m. 배정 없으면 모두 G-1 쪽 문(E-1)으로.
        links = [Link("Z", "G-1", 10, 4, "평지"), Link("Z", "G-2", 50, 4, "평지"),
                 Link("G-1", "E-1", 1, 2.35, "평지"), Link("E-1", "OUT", 1, 2.35, "문"),
                 Link("G-2", "E-2", 1, 2.35, "평지"), Link("E-2", "OUT", 1, 2.35, "문")]
        net = Network({"Z": 300}, links)
        free = egress.simulate(net, P, SAME_TIME)
        self.assertAlmostEqual(free.door_counts.get("E-1", 0), 300, delta=1e-6)
        moved = egress.simulate(net, P, {**SAME_TIME, "구역_게이트": {"Z": "G-2"}})
        self.assertAlmostEqual(moved.door_counts.get("E-2", 0), 300, delta=1e-6)
        half = egress.simulate(net, P, {**SAME_TIME, "구역_게이트": {"Z": "G-2"}, "배정_따름_비율": 0.5})
        self.assertAlmostEqual(half.door_counts.get("E-1", 0), 150, delta=1e-6)
        none = egress.simulate(net, P, {**SAME_TIME, "구역_게이트": {"Z": "G-2"}, "배정_따름_비율": 0.0})
        self.assertAlmostEqual(none.finish_s, free.finish_s)


if __name__ == "__main__":
    unittest.main()
