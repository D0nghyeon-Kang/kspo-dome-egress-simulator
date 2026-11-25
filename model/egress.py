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


def _sections(spec: str) -> set[str]:
    """'S01~S15' → {'S01', ..., 'S15'}; 'S05' → {'S05'}."""
    if "~" not in spec:
        return {spec}
    a, b = spec.split("~")
    return {f"S{n:02d}" for n in range(int(a[1:]), int(b[1:]) + 1)}


def _apply_audience(net: Network, params: dict, scenario: dict) -> Network:
    """공연별 관객 배치.
    - 제외_구역: 구역ID 'Z2-S16-P2-C05'의 둘째 칸(S16)이 목록에 있으면 0명
    - 구역군_인원: {'S01~S15': 2450} 처럼 묶음별 인원을 정하면 그 묶음 좌석에 비례 배분
    - 플로어_인원: params['플로어']의 플로어 구역(게이트 홀로 바로 이어짐)에 똑같이 나눔
    - 관객_수: 위에서 정하지 않은 나머지 판매 좌석에 (관객_수 - 정한 인원)을 비례 배분
    """
    excl = set(scenario.get("제외_구역", []))
    zones = dict(net.zones)
    for zone in zones:
        section = zone.split("-", 2)
        if len(section) > 1 and section[1] in excl:
            zones[zone] = 0.0
    fixed = 0.0
    grouped: set[str] = set()
    for spec, count in scenario.get("구역군_인원", {}).items():
        secs = _sections(spec)
        members = [z for z in zones if len(z.split("-", 2)) > 1 and z.split("-", 2)[1] in secs]
        tot = sum(zones[z] for z in members)
        if not tot:
            raise ValueError(f"구역군 {spec}에 판매 좌석이 없습니다.")
        for z in members:
            zones[z] = zones[z] * float(count) / tot
        grouped.update(members)
        fixed += float(count)
    links = list(net.links)
    floor_n = float(scenario.get("플로어_인원", 0) or 0)
    if floor_n:
        fl = params.get("플로어")
        if not fl:
            raise ValueError("params에 '플로어' 경로 설정이 없습니다.")
        names = list(fl["구역"])
        for name in names:
            zones[name] = floor_n / len(names)
            links.append(Link(name, fl["구역"][name], float(fl["길이_m"]), float(fl["폭_m"]), fl.get("종류", "평지")))
            grouped.add(name)
        fixed += floor_n
    if "관객_수" in scenario:
        audience = float(scenario["관객_수"])
        if not audience.is_integer() or audience <= 0:
            raise ValueError("실제 관객 수는 1명 이상의 정수로 입력하세요.")
        rest = [z for z in zones if z not in grouped]
        tot = sum(zones[z] for z in rest)
        left = audience - fixed
        if left < 0:
            raise ValueError("구역군·플로어 인원의 합이 관객 수보다 많습니다.")
        if left > 0 and not tot:
            raise ValueError("관객을 배정할 판매 좌석을 선택하세요.")
        k = left / tot if tot else 0.0
        for z in rest:
            zones[z] = zones[z] * k
    return Network(zones, links)


def simulate(net: Network, params: dict, scenario: dict | None = None, max_hours: float = 6) -> Result:
    scenario = scenario or {}
    if "문_폭_m" in scenario:
        # 확인 안 된 외부 문 폭을 바꿔 보는 민감도 시나리오: 종류가 '문'인 선의 폭을 모두 이 값으로
        w = float(scenario["문_폭_m"])
        net = Network(net.zones, [Link(l.a, l.b, l.length_m, w, l.kind) if l.kind == "문" else l for l in net.links])
    if scenario.get("제외_구역") or "관객_수" in scenario or scenario.get("구역군_인원") or scenario.get("플로어_인원"):
        net = _apply_audience(net, params, scenario)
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

    # 출발 일정: 구역 인원을 premove 구간에 고르게 나눔 (+ 시나리오 구역 지연)
    p0, p1 = (0, 0) if scenario.get("동시_출발") else scenario.get("premove_min", params["premove_min"])
    departures: dict[int, list[tuple[str, float, str]]] = defaultdict(list)
    for zone, people in net.zones.items():
        if people <= 0:
            continue
        delay_s = 60 * sum(v for prefix, v in zone_delay_min.items() if zone.startswith(prefix))
        start, end = delay_s + 60 * p0, delay_s + 60 * p1
        n_steps = max(1, round((end - start) / dt))
        g = gate_of(zone)
        # 배정을 따르는 비율(기본 1). 나머지는 배정 없이 가까운 길로 감
        follow = float(scenario.get("배정_따름_비율", 1.0)) if g else 1.0
        for i in range(n_steps):
            if follow < 1.0:
                departures[int(round(start / dt)) + i].append((zone, people / n_steps * follow, g))
                departures[int(round(start / dt)) + i].append((zone, people / n_steps * (1.0 - follow), ""))
            else:
                departures[int(round(start / dt)) + i].append((zone, people / n_steps, g))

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
        # 4) 1분마다 기록
        if (step + 1) * dt % 60 == 0:
            minute = int((step + 1) * dt // 60)
            qsum = {p: sum(q.values()) for p, q in queues.items()}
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
        if done >= total - 1e-6 and not departures and not any(sum(q.values()) > 1e-6 for q in queues.values()) and not arrivals:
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
