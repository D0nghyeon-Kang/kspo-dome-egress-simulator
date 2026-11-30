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
    def test_floor_announcement_waits_only_for_early_ready_spectators(self):
        net = Network({"Z": 120}, [Link("Z", "OUT", 1, 100, "문")])
        sc = {"premove_min": [1, 2], "구역_출발_지연_분": {"Z": 1.5}}
        def exits(mode, follow=1):
            return egress.simulate(net, P, {**sc, "시차_방식": mode, "시차_안내_준수율": follow}).door_out_by_step["Z"]
        # 10 people become ready every 5s starting at 60s. One step for the door.
        self.assertEqual(exits("안내방송"), {19: 70, **dict.fromkeys(range(20, 25), 10)})
        self.assertEqual(exits("개별지연"), dict.fromkeys(range(31, 43), 10))
        self.assertEqual(exits("안내방송", 0), dict.fromkeys(range(13, 25), 10))
        mixed = exits("안내방송", 0.5)
        self.assertEqual(mixed[13], 5)
        self.assertEqual(mixed[19], 40)
        self.assertEqual(sum(mixed.values()), 120)
        early = {**sc, "시차_방식": "안내방송", "구역_출발_지연_분": {"Z": 0.5}}
        self.assertEqual(egress.simulate(net, P, early).door_out_by_step["Z"], exits("안내방송", 0))

    def test_queue_keeps_arrival_order_across_stops_and_mixes_simultaneous_routes(self):
        q = egress.PassageQueue()
        q.enter(0, "A", 6)
        q.enter(0, "B", 4)
        first, step = q.serve(5)
        self.assertEqual((dict(first), step), ({"A": 3, "B": 2}, 0))
        q.enter(1, "C", 2)
        self.assertEqual(q.serve(0)[1], None)
        second, step = q.serve(6)
        self.assertEqual((dict(second), step), ({"A": 3, "B": 2, "C": 1}, 0))
        self.assertEqual(q.serve(1), ({"C": 1}, 1))
        self.assertEqual(q.size, 0)

    def test_single_link_wait_excludes_travel_queue_duration_counts_overlaps_once(self):
        params = {**P, "dt_s": 5, "boundary_m": 0, "specific_flow": {"문": 1}}
        net = Network({"A": 12, "B": 12}, [Link("A", "OUT", 1, 1, "문"), Link("B", "OUT", 1, 1, "문")])
        res = egress.simulate(net, params, SAME_TIME)
        self.assertEqual(res.max_wait_s, {"A→OUT": 10, "B→OUT": 10})
        self.assertEqual(res.max_queue, {"A→OUT": 7, "B→OUT": 7})
        self.assertEqual(res.queue_duration_s, 10)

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
        # 출구별 통로 길이(floor_passages)가 있으면 기본값(floor_tunnel_m) 대신 그 길이를 더함
        longer = egress.show_layout(net, sc, {**params, "floor_passages": {"W": {"길이_m": 9.0}}})
        west9 = next(l for l in longer.links if l.a == "Z1-F1-FX00" and l.b == "W")
        self.assertAlmostEqual(west9.length_m - west.length_m, 9.0 - 2.0)
        east9 = next(l for l in longer.links if l.a == "Z1-F1-FX00" and l.b == "E")
        self.assertAlmostEqual(east9.length_m, next(l for l in laid.links if l.a == "Z1-F1-FX00" and l.b == "E").length_m)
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

    def test_jam_model(self):
        """정체 모델: 좌석 통로 한도, 대기 공간(꽉 차면 앞이 막힘), 목적지에 따른 문 고르기. 없으면 기존 계산과 같음."""
        # Z2-S01-A(300명) → H(홀) → E-1 → OUT. 선은 넓고 문만 2.35m
        links = [Link("Z2-S01-A", "H", 10, 20, "평지"), Link("H", "E-1", 5, 4, "평지"), Link("E-1", "OUT", 1, 2.35, "문")]
        net = Network({"Z2-S01-A": 300}, links)
        plain = egress.simulate(net, P, SAME_TIME)
        self.assertAlmostEqual(egress.simulate(net, P, {**SAME_TIME, "정체_모델": {}}).finish_s, plain.finish_s)
        # 좌석 통로: 구역에서 1명/초만 나올 수 있으면 300명이 나오는 데만 300초. 좌석에서부터 줄이 생김
        slow = egress.simulate(net, P, {**SAME_TIME, "정체_모델": {"좌석_통로_명_초": {"2": 1.0}}})
        self.assertGreaterEqual(slow.finish_s, 300)
        self.assertGreater(slow.finish_s, plain.finish_s)
        self.assertGreater(slow.max_queue["Z2-S01-A→H"], 250)
        self.assertEqual(slow.max_queue.get("E-1→OUT", 0), 0)  # 통로가 문보다 느려 문 앞에는 줄이 없음
        # 대기 공간: 문 앞(E-1)에는 5m × 4m × 2명/㎡ = 40명, 홀(H)에는 10 × 20 × 2 = 400명까지만 설 수 있음
        tight = egress.simulate(net, P, {**SAME_TIME, "정체_모델": {"대기_밀도_명_m2": 2.0}})
        self.assertLessEqual(tight.max_queue["E-1→OUT"], 40 + 1e-6)
        self.assertGreater(plain.max_queue["E-1→OUT"], 100)  # 기존 계산에서는 문 앞에 제한 없이 섬
        self.assertGreater(tight.max_queue["H→E-1"], 100)  # 문 앞이 차서 홀에 줄이 섬
        self.assertAlmostEqual(sum(tight.door_counts.values()), 300, delta=1e-6)
        packed = egress.simulate(net, P, {**SAME_TIME, "정체_모델": {"대기_밀도_명_m2": 0.5}})  # 홀 100명, 문 앞 10명
        self.assertGreater(packed.max_queue["Z2-S01-A→H"], 150)  # 홀도 차서 좌석에서 기다림
        self.assertAlmostEqual(sum(packed.door_counts.values()), 300, delta=1e-6)
        # 문 고르기: 좌석에서 두 문까지 건물 안 거리는 같고, 역은 E-2 쪽이 100m 더 가까움
        fork = Network({"Z2-S01-A": 300}, [Link("Z2-S01-A", "E-1", 20, 4, "평지"), Link("Z2-S01-A", "E-2", 20, 4, "평지"),
                                           Link("E-1", "OUT", 1, 2.35, "문"), Link("E-2", "OUT", 1, 2.35, "문")])
        even = egress.simulate(fork, P, SAME_TIME)
        self.assertAlmostEqual(even.door_counts["E-1"], 150, delta=1e-6)
        dests = [{"이름": "역", "비율": 60, "문밖_m": {"E-1": 300, "E-2": 200}}, {"이름": "기타", "비율": 40, "문밖_m": {"E-1": 100, "E-2": 100}}]
        skew = egress.simulate(fork, P, {**SAME_TIME, "정체_모델": {"목적지": dests, "문밖_가중": 1.0}})
        self.assertAlmostEqual(skew.door_counts["E-2"], 300 * (.6 + .4 / 2), delta=1e-6)  # 역으로 가는 60%는 모두 E-2, 나머지는 반반
        by_dest = skew.door_out_by_destination
        self.assertEqual(set(by_dest["역"]), {"E-2"})
        self.assertAlmostEqual(sum(by_dest["역"]["E-2"].values()), 180)
        for door, steps in skew.door_out_by_step.items():
            for step, people in steps.items():
                self.assertAlmostEqual(sum(d.get(door, {}).get(step, 0) for d in by_dest.values()), people)
        ignore = egress.simulate(fork, P, {**SAME_TIME, "정체_모델": {"목적지": dests, "문밖_가중": 0.0}})
        self.assertAlmostEqual(ignore.door_counts["E-2"], 150, delta=1e-6)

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
