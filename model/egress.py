"""KSPO DOME 공연 퇴장 계산 모델 v1.

설계서: 노션 '퇴장 계산 모델 설계서 v1'
- 공연장을 점(구역·출입구·계단·복도·외부 문·OUT)과 선(길이·폭·종류)으로 나타냅니다.
- 점마다 OUT까지 가장 짧은 길로 갑니다. 거의 같은 길이(5m 이내)인 길이 여럿이면
  통과 가능 인원에 비례해 나눠 갑니다. (예: 한 게이트의 방풍실 3곳) 닫힌 문은 뺍니다.
- 5초마다 선별로 '통과 가능 인원'만큼만 내보내고 나머지는 줄에 세웁니다.
- 통과한 사람은 (선 길이 ÷ 보행 속도) 뒤에 다음 점에 도착해 다음 선의 줄에 섭니다.

v1 단순화: 줄이 아무리 길어도 앞 구간을 막지 않는다고 봅니다(대기 공간 무제한).

사용법
  python3 -m model.egress --data data/processed/sample --scenario S0 --out results/S0
"""

from __future__ import annotations

import argparse
import csv
import heapq
import json
import math
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

OUT = "OUT"
LINK_TYPES = ("평지", "계단", "문")


# ---------------------------------------------------------------- 입력

@dataclass
class Link:
    a: str
    b: str
    length_m: float
    width_m: float
    kind: str  # 평지 / 계단 / 문

    @property
    def key(self) -> tuple[str, str]:
        return (self.a, self.b)


@dataclass
class Network:
    zones: dict[str, float]  # 구역ID → 인원
    links: list[Link]

    def neighbors(self) -> dict[str, list[tuple[str, Link]]]:
        """선은 양방향으로 지날 수 있다고 봅니다."""
        adj: dict[str, list[tuple[str, Link]]] = defaultdict(list)
        for link in self.links:
            adj[link.a].append((link.b, link))
            adj[link.b].append((link.a, link))
        return adj


def read_seats(path: Path) -> dict[str, float]:
    """seats.csv: 구역ID, 층, 좌석수, 플로어여부 (+ 선택: 판매여부)."""
    zones: dict[str, float] = {}
    with path.open(encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            zone = row["구역ID"].strip()
            seats = float(row["좌석수"])
            sold = row.get("판매여부", "Y").strip().upper() not in ("N", "0", "아니오", "미판매")
            zones[zone] = seats if sold else 0.0
    return zones


def read_links(path: Path) -> list[Link]:
    """links.csv: 출발점, 도착점, 길이_m, 폭_m, 종류(평지/계단/문), 메모."""
    links = []
    with path.open(encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            kind = row["종류"].strip()
            if kind not in LINK_TYPES:
                raise ValueError(f"links.csv 종류는 {LINK_TYPES} 중 하나여야 합니다: {kind}")
            links.append(
                Link(row["출발점"].strip(), row["도착점"].strip(), float(row["길이_m"]), float(row["폭_m"]), kind)
            )
    return links


def load_network(data_dir: Path) -> Network:
    return Network(read_seats(data_dir / "seats.csv"), read_links(data_dir / "links.csv"))


DEFAULT_PARAMS = {
    "dt_s": 5,
    "specific_flow": {"평지": 1.3, "문": 1.3, "계단": 1.0},  # 명/초/m (유효 폭 기준)
    "boundary_m": 0.15,  # 유효 폭 = 실제 폭 - 2 × 이 값
    "speed_mps": {"평지": 1.0, "문": 1.0, "계단": 0.7},
    "premove_min": [0, 10],  # 종료 후 출발이 고르게 퍼지는 구간(분)
    "scenarios": {"S0": {"설명": "기본"}},
}


def load_params(path: Path | None) -> dict:
    params = json.loads(json.dumps(DEFAULT_PARAMS))
    if path and path.exists():
        user = json.loads(path.read_text(encoding="utf-8"))
        for k, v in user.items():
            if isinstance(v, dict) and isinstance(params.get(k), dict) and k != "scenarios":
                params[k].update(v)
            else:
                params[k] = v
    return params


# ---------------------------------------------------------------- 경로

ROUTE_TOLERANCE_M = 5.0  # 이 거리 차이 안의 길은 '똑같이 가까운 길'로 보고 나눠서 감


def next_hops(net: Network, closed: set[str], params: dict) -> dict[str, list[tuple[str, float]]]:
    """점마다 OUT 쪽으로 갈 다음 점과 나눠 가는 비율.

    - OUT까지 거리(m)가 가장 짧은 길을 기본으로 고릅니다. (닫힌 문은 뺍니다)
    - 거리 차이가 ROUTE_TOLERANCE_M 안인 길이 여럿이면(예: 한 게이트의 방풍실 3곳,
      양쪽 게이트까지 거리가 같은 복도) 각 길의 통과 가능 인원에 비례해 나눠 갑니다.
    반환: 점 → [(다음 점, 비율), ...]
    """
    adj = net.neighbors()
    dist = {OUT: 0.0}
    heap = [(0.0, OUT)]
    while heap:
        d, node = heapq.heappop(heap)
        if d > dist.get(node, math.inf):
            continue
        for other, link in adj[node]:
            if other in closed:
                continue
            nd = d + link.length_m
            if nd < dist.get(other, math.inf):
                dist[other] = nd
                heapq.heappush(heap, (nd, other))
    for zone in net.zones:
        if zone not in dist:
            raise ValueError(f"{zone}에서 OUT까지 갈 수 있는 길이 없습니다 (닫힌 문: {sorted(closed)})")

    def capacity(link: Link) -> float:
        return params["specific_flow"][link.kind] * max(link.width_m - 2 * params["boundary_m"], 0.0)

    hops: dict[str, list[tuple[str, float]]] = {}
    for node, d in dist.items():
        if node == OUT:
            continue
        cands = [
            (other, capacity(link))
            for other, link in adj[node]
            if other in dist and dist[other] < d and dist[other] + link.length_m <= d + ROUTE_TOLERANCE_M
        ]
        total = sum(c for _, c in cands)
        hops[node] = sorted((o, c / total if total > 0 else 1 / len(cands)) for o, c in cands)
    return hops


# ---------------------------------------------------------------- 계산

@dataclass
class Result:
    total_people: float
    finish_s: float
    t90_s: float
    door_counts: dict[str, float]
    max_queue: dict[str, float]
    max_wait_s: dict[str, float]
    timeline: list[dict] = field(default_factory=list)
    routes: dict[str, list[str]] = field(default_factory=dict)
    door_out_by_step: dict[str, dict[int, float]] = field(default_factory=dict)  # 외부 문 → {스텝: 나간 인원}


def departure_weights(steps: int, profile: str) -> list[float]:
    """Uniform-step multipliers. Integrate the triangular distribution over each step."""
    if profile == "uniform":
        return [1.0] * steps
    if profile != "centered":
        raise ValueError(f"알 수 없는 출발 분포: {profile}")

    def cdf(x):
        return 2 * x * x if x <= 0.5 else 1 - 2 * (1 - x) ** 2

    return [steps * (cdf((i + 1) / steps) - cdf(i / steps)) for i in range(steps)]


FLOOR_GRID = 3  # 플로어 블록을 가로·세로 몇 칸으로 나눠 칸마다 출구까지 거리를 잴지
FLOOR_AISLE_M = (20.0, 4.0)  # [가정 F] 플로어 블록 → 출구까지 평지 통로의 길이·폭(m). 블록 위치가 있으면 길이는 실제 거리로 잰다


def _sections(spec: str) -> set[str]:
    """'S01~S15' → {'S01', ..., 'S15'}; 'S05' → {'S05'}."""
    if "~" not in spec:
        return {spec}
    a, b = spec.split("~")
    return {f"S{n:02d}" for n in range(int(a[1:]), int(b[1:]) + 1)}


def show_layout(net: Network, scenario: dict, params: dict | None = None) -> Network:
    """공연별 좌석 배치를 구역 인원과 선에 반영합니다.

    - 제외_구역: 구역ID 'Z2-S16-P2-C05'의 둘째 칸(S16)이 목록에 있으면 0명. 플로어 블록 이름(F1)도 쓸 수 있습니다.
    - 구역_인원 {구역: 명}: 그 공연에서 해당 구역에 앉은 인원. 구역 안의 출입구별 배분 비율은 seats.csv를 따릅니다.
      'S01~S15'처럼 묶음으로 주면 그 묶음의 좌석 수에 비례해 나눕니다(구역군_인원이라는 이름으로 줘도 같습니다).
    - 플로어 {블록: {"좌석": 명, "위치": [동쪽 m, 북쪽 m]}}: 공연마다 까는 플로어 의자석. 플로어는 넓게 트인 공간이라
      한 점에 모으지 않고, 블록 위치에서 쓸 수 있는 둘레 출구(플로어_출구, 없으면 params의 floor_exits 전부)마다
      실제 거리(+객석 아래 통로 floor_tunnel_m)만큼의 길을 놓습니다. 어느 출구로 갈지는 다른 구역과 같은 규칙
      (밖까지 가장 짧은 길, 거의 같으면 통과 가능 인원에 비례)으로 정해집니다. 구역 이름은 'Z1-블록-FX'.
      "위치" 대신 "출구": 점 하나만 주면 그 점으로 가는 통로 하나만 놓습니다(구역 이름 'Z1-블록-출구').
    - 플로어_인원: 플로어 관객 수를 직접 줄 때. 플로어 블록이 있으면 블록 좌석 수에 비례해 이 인원으로 맞추고,
      블록이 없으면 params['플로어_기본경로']의 플로어 구역(게이트 홀로 바로 이어지는 가정 경로)에 똑같이 나눕니다.
    - 관객_수: 구역_인원·플로어로 정한 인원을 먼저 채우고, 남은 인원을 나머지 판매 좌석에 좌석 수 비례로 나눕니다.
      (정한 인원보다 관객 수가 적으면 정한 인원을 같은 비율로 줄입니다.)
    """
    excl = set(scenario.get("제외_구역", []))
    zones = dict(net.zones)
    links = net.links
    for zone in zones:
        section = zone.split("-", 2)
        if len(section) > 1 and section[1] in excl:
            zones[zone] = 0.0
    fixed: set[str] = set()
    for section, people in {**scenario.get("구역군_인원", {}), **scenario.get("구역_인원", {})}.items():
        wanted = _sections(section)
        members = [z for z in net.zones if z.split("-", 2)[1:2] and z.split("-", 2)[1] in wanted and z.split("-", 2)[1] not in excl]
        if not any(z.split("-", 2)[1:2] and z.split("-", 2)[1] in wanted for z in net.zones):
            raise ValueError(f"구역_인원의 {section} 구역이 좌석 자료에 없습니다.")
        if not members:
            continue
        seats = sum(net.zones[z] for z in members)
        for z in members:
            zones[z] = float(people) * (net.zones[z] / seats if seats else 1 / len(members))
        fixed.update(members)
    floor_n = scenario.get("플로어_인원")
    floor_n = None if floor_n in (None, "") else float(floor_n)
    blocks = {b: spec for b, spec in (scenario.get("플로어") or {}).items() if b not in excl}
    if blocks:
        nodes = {n for link in net.links for n in (link.a, link.b)}
        links = list(net.links)
        exits = (params or {}).get("floor_exits", {})
        tunnel = float((params or {}).get("floor_tunnel_m", 0.0))
        block_seats = sum(float(spec["좌석"]) for spec in blocks.values())
        scale = floor_n / block_seats if floor_n is not None and block_seats else 1.0  # 플로어 인원을 직접 준 경우
        for block, spec in blocks.items():
            if "위치" in spec:
                # 블록 크기가 있으면 칸으로 나눠, 칸마다 자기 위치에서 출구까지의 거리를 잰다(같은 블록 안에서도 갈 곳이 갈림)
                width, depth = spec.get("크기", (0.0, 0.0))
                n = FLOOR_GRID if width or depth else 1
                for i in range(n):
                    for j in range(n):
                        zone = f"Z1-{block}-FX{i}{j}" if n > 1 else f"Z1-{block}-FX"
                        x = spec["위치"][0] + ((i + .5) / n - .5) * width
                        y = spec["위치"][1] + ((j + .5) / n - .5) * depth
                        for exit_ in scenario.get("플로어_출구") or list(exits):
                            if exit_ not in nodes or exit_ not in exits:
                                raise ValueError(f"플로어 출구 {exit_}가 연결망에 없습니다.")
                            dx, dy = exits[exit_][0] - x, exits[exit_][1] - y
                            links.append(Link(zone, exit_, math.sqrt(dx * dx + dy * dy) + tunnel, FLOOR_AISLE_M[1], "평지"))
                        zones[zone] = float(spec["좌석"]) * scale / (n * n)
                        fixed.add(zone)
            else:
                if spec["출구"] not in nodes:
                    raise ValueError(f"플로어 {block}의 출구 {spec['출구']}가 연결망에 없습니다.")
                zone = f"Z1-{block}-{spec['출구']}"
                links.append(Link(zone, spec["출구"], FLOOR_AISLE_M[0], FLOOR_AISLE_M[1], "평지"))
                zones[zone] = float(spec["좌석"]) * scale
                fixed.add(zone)
    elif floor_n:
        route = (params or {}).get("플로어_기본경로")
        if not route:
            raise ValueError("params에 '플로어_기본경로' 설정이 없습니다.")
        links = list(net.links)
        for name, hall in route["구역"].items():
            zones[name] = floor_n / len(route["구역"])
            links.append(Link(name, hall, float(route["길이_m"]), float(route["폭_m"]), route.get("종류", "평지")))
            fixed.add(name)
    if "관객_수" in scenario:
        audience = float(scenario["관객_수"])
        if not audience.is_integer() or audience <= 0:
            raise ValueError("실제 관객 수는 1명 이상의 정수로 입력하세요.")
        held = sum(zones[z] for z in fixed)
        rest = sum(n for z, n in zones.items() if z not in fixed)
        if not held + rest:
            raise ValueError("관객을 배정할 판매 좌석을 선택하세요.")
        if audience <= held or not rest:
            k_fixed, k_rest = audience / held, 0.0
        else:
            k_fixed, k_rest = 1.0, (audience - held) / rest
        zones = {z: n * (k_fixed if z in fixed else k_rest) for z, n in zones.items()}
    return Network(zones, links)


def simulate(net: Network, params: dict, scenario: dict | None = None, max_hours: float = 6) -> Result:
    scenario = scenario or {}
    if "문_폭_m" in scenario:
        # 확인 안 된 외부 문 폭을 바꿔 보는 민감도 시나리오: 종류가 '문'인 선의 폭을 모두 이 값으로
        w = float(scenario["문_폭_m"])
        net = Network(net.zones, [Link(l.a, l.b, l.length_m, w, l.kind) if l.kind == "문" else l for l in net.links])
    if any(scenario.get(k) for k in ("제외_구역", "구역_인원", "구역군_인원", "플로어", "플로어_인원")) or "관객_수" in scenario:
        net = show_layout(net, scenario, params)
    if "문_통과량" in scenario:
        # 문 통과량(명/초/m) 민감도: 0.92 경기장 관찰 평균 ~ 1.3 SFPE·IMO 최대
        params = {**params, "specific_flow": {**params["specific_flow"], "문": float(scenario["문_통과량"])}}
    dt = float(params["dt_s"])
    closed = set(scenario.get("닫는_문", []))
    zone_delay_min: dict[str, float] = scenario.get("구역_출발_지연_분", {})
    hops = next_hops(net, closed, params)
    # 구역별 출구 배정: {구역 접두어(예: 'Z2-S05'): 게이트 홀(예: 'G-2-2')}. 배정된 관객은 다른 게이트 홀을 닫은 길로만 갑니다.
    zone_gate: dict[str, str] = scenario.get("구역_게이트", {})
    halls = sorted({n for link in net.links for n in (link.a, link.b) if n.startswith("G-")})
    hops_by: dict[str, dict] = {"": hops}
    for gate in sorted(set(zone_gate.values())):
        if gate not in halls:
            raise ValueError(f"배정한 게이트 {gate}가 연결망에 없습니다")
        hops_by[gate] = next_hops(net, closed | (set(halls) - {gate}), params)

    def gate_of(zone: str) -> str:
        best = ""
        for prefix in zone_gate:
            if zone.startswith(prefix) and len(prefix) > len(best):
                best = prefix
        return zone_gate[best] if best else ""

    link_by_pair = {}
    for link in net.links:
        link_by_pair[(link.a, link.b)] = link
        link_by_pair[(link.b, link.a)] = link

    def cap_per_step(link: Link) -> float:
        eff = max(link.width_m - 2 * params["boundary_m"], 0.0)
        return params["specific_flow"][link.kind] * eff * dt

    def travel_steps(link: Link) -> int:
        return max(1, math.ceil(link.length_m / params["speed_mps"][link.kind] / dt))

    # 구역별 출발 시차는 분포의 모양과 총인원을 보존한다.
    p0, p1 = (0, 0) if scenario.get("동시_출발") else scenario.get("premove_min", params["premove_min"])
    if not 0 <= p0 <= p1:
        raise ValueError("출발 범위는 0 이상이고 시작이 끝보다 늦을 수 없습니다.")
    n_steps = max(1, round(60 * (p1 - p0) / dt))
    weights = departure_weights(n_steps, scenario.get("premove_profile", "uniform"))
    departures: dict[int, list[tuple[str, float, str]]] = defaultdict(list)
    for zone, people in net.zones.items():
        if people <= 0:
            continue
        delay_s = 60 * sum(v for prefix, v in zone_delay_min.items() if zone.startswith(prefix))
        first_step = int(round((delay_s + 60 * p0) / dt))
        per_step = people / n_steps
        g = gate_of(zone)
        # 배정을 따르는 비율(기본 1). 나머지는 배정 없이 가까운 길로 감
        follow = float(scenario.get("배정_따름_비율", 1.0)) if g else 1.0
        for i, weight in enumerate(weights):
            if follow < 1.0:
                departures[first_step + i].append((zone, per_step * weight * follow, g))
                departures[first_step + i].append((zone, per_step * weight * (1.0 - follow), ""))
            else:
                departures[first_step + i].append((zone, per_step * weight, g))

    # 상태: 선(방향 포함)별 줄. 배정 게이트(없으면 '')별로 나눠 들고, 통과 인원은 줄 비율대로 나눔
    queues: dict[tuple[str, str], dict[str, float]] = defaultdict(lambda: defaultdict(float))
    arrivals: dict[int, list[tuple[tuple[str, str], float, str]]] = defaultdict(list)
    passed_minute: dict[tuple[str, str], float] = defaultdict(float)
    max_queue: dict[str, float] = defaultdict(float)
    max_wait: dict[str, float] = defaultdict(float)
    door_counts: dict[str, float] = defaultdict(float)
    door_out: dict[str, dict[int, float]] = defaultdict(lambda: defaultdict(float))
    out_by_step: list[float] = []
    total = sum(net.zones.values())
    done = 0.0
    timeline = []
    limit = int(max_hours * 3600 / dt)

    def name(pair):
        return f"{pair[0]}→{pair[1]}"

    for step in range(limit):
        # 1) 도착: 다음 선의 줄에 서거나 OUT으로 나감
        out_now = 0.0
        for pair, amount, g in arrivals.pop(step, []):
            if pair[1] == OUT:
                out_now += amount
                door_counts[pair[0]] += amount
                door_out[pair[0]][step] += amount
            else:
                for nxt, share in hops_by[g][pair[1]]:
                    queues[(pair[1], nxt)][g] += amount * share
        # 2) 출발: 구역에서 다음 선의 줄에 섬
        for zone, amount, g in departures.pop(step, []):
            for nxt, share in hops_by[g][zone]:
                queues[(zone, nxt)][g] += amount * share
        # 3) 통과: 선마다 통과 가능 인원만큼 내보냄
        for pair, by_gate in list(queues.items()):
            waiting = sum(by_gate.values())
            if waiting <= 1e-9:
                continue
            link = link_by_pair[pair]
            cap = cap_per_step(link)
            take = min(waiting, cap)
            remaining = waiting - take
            arrive = step + travel_steps(link)
            for g, amt in list(by_gate.items()):
                if amt <= 0:
                    continue
                t = take * (amt / waiting)
                by_gate[g] = amt - t
                arrivals[arrive].append((pair, t, g))
            if remaining > max_queue.get(name(pair), 0.0) + 1e-9:
                max_queue[name(pair)] = remaining
                max_wait[name(pair)] = remaining / cap * dt if cap > 0 else math.inf
            passed_minute[pair] += take
        done += out_now
        out_by_step.append(done)
        qsum = {p: sum(q.values()) for p, q in queues.items()}
        finished = done >= total - 1e-6 and not departures and not arrivals and not any(q > 1e-6 for q in qsum.values())
        # 마지막 1분 미만도 해당 분의 통과량에 포함한다.
        if (step + 1) * dt % 60 == 0 or finished:
            minute = math.ceil((step + 1) * dt / 60)
            for pair in set(passed_minute) | {p for p, q in qsum.items() if q > 1e-9}:
                timeline.append(
                    {
                        "분": minute,
                        "선": name(pair),
                        "통과_인원": round(passed_minute.get(pair, 0.0), 1),
                        "대기_인원": round(qsum.get(pair, 0.0), 1),
                    }
                )
            passed_minute.clear()
        if finished:
            break
    else:
        raise RuntimeError(f"{max_hours}시간 안에 퇴장이 끝나지 않았습니다. 폭이 0인 선이 있는지 확인하세요.")

    finish_s = len(out_by_step) * dt if total else 0.0
    t90_s = next((i + 1) * dt for i, v in enumerate(out_by_step) if v >= 0.9 * total) if total else 0.0
    return Result(
        total_people=total,
        finish_s=finish_s,
        t90_s=t90_s,
        door_counts=dict(door_counts),
        max_queue=dict(max_queue),
        max_wait_s=dict(max_wait),
        timeline=timeline,
        routes={node: [f"{n} ({share:.0%})" for n, share in nh] for node, nh in hops.items()},
        door_out_by_step={d: dict(v) for d, v in door_out.items()},
    )


# ---------------------------------------------------------------- 출력

def round1(x: float) -> float:
    """소수 첫째 자리 반올림(.5는 올림). 브라우저(JS Math.round)와 같은 값을 내려고 씁니다."""
    return math.floor(x * 10 + 0.5) / 10


def summarize(res: Result, params: dict, scenario_name: str, scenario: dict) -> dict:
    top = sorted(res.max_wait_s.items(), key=lambda kv: kv[1], reverse=True)[:5]
    settings = {k: params[k] for k in ("dt_s", "specific_flow", "boundary_m", "speed_mps", "premove_min")}
    settings["premove_min"] = [0, 0] if scenario.get("동시_출발") else scenario.get("premove_min", params["premove_min"])
    if "premove_profile" in scenario:
        settings["premove_profile"] = scenario["premove_profile"]
    if "문_통과량" in scenario:
        settings["specific_flow"] = {**params["specific_flow"], "문": float(scenario["문_통과량"])}
    return {
        "시나리오": scenario_name,
        "설명": scenario.get("설명", ""),
        "총_인원": round(res.total_people),
        "전원_퇴장_분": round1(res.finish_s / 60),
        "90%_퇴장_분": round1(res.t90_s / 60),
        "병목_상위5": [{"선": k, "최대_대기_초": round(v), "최대_대기_인원": round(res.max_queue[k])} for k, v in top],
        "외부_문별_인원": {k: round(v) for k, v in sorted(res.door_counts.items())},
        "사용한_기준값": settings,
    }


def write_outputs(res: Result, summary: dict, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    with (out_dir / "timeline.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["분", "선", "통과_인원", "대기_인원"])
        writer.writeheader()
        writer.writerows(res.timeline)


def main() -> None:
    parser = argparse.ArgumentParser(description="KSPO DOME 퇴장 계산 모델 v1")
    parser.add_argument("--data", default="data/processed/sample", help="seats.csv·links.csv·params.json 폴더")
    parser.add_argument("--scenario", default="S0")
    parser.add_argument("--out", default=None, help="결과 폴더 (기본: results/<시나리오>)")
    args = parser.parse_args()

    data_dir = Path(args.data)
    params = load_params(data_dir / "params.json")
    scenario = params["scenarios"].get(args.scenario)
    if scenario is None:
        raise SystemExit(f"params.json에 시나리오 {args.scenario}가 없습니다: {list(params['scenarios'])}")
    net = load_network(data_dir)
    res = simulate(net, params, scenario)
    summary = summarize(res, params, args.scenario, scenario)
    write_outputs(res, summary, Path(args.out or f"results/{args.scenario}"))
    print(json.dumps({k: summary[k] for k in ("시나리오", "총_인원", "전원_퇴장_분", "90%_퇴장_분")}, ensure_ascii=False))
    for row in summary["병목_상위5"]:
        print(f"  병목 {row['선']}: 최대 대기 {row['최대_대기_초']}초 ({row['최대_대기_인원']}명)")


if __name__ == "__main__":
    main()
