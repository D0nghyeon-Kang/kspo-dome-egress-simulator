"""구역별 출구 배정 찾기.

"가장 빠른 문"을 사람마다 알려 주면 모두 같은 문으로 몰려 그 문이 새 병목이 됩니다.
그래서 구역(좌석 블록)마다 게이트를 하나씩 정하고, **모든 관객이 그 배정을 따른다고 두고 다시 계산**합니다.

찾는 방법(탐욕적 개선):
  1. 처음에는 배정 없이(가까운 게이트로) 계산합니다.
  2. 구역 하나를 다른 게이트로 옮기는 모든 경우를 계산해, 가장 긴 대기가 가장 많이 줄어드는 한 수를 고릅니다.
     - 옮겨도 되는 게이트: 원래 게이트보다 걷는 거리가 MAX_EXTRA_M 이내로 늘어나는 곳
     - 전원 퇴장 시간이 기본보다 MAX_SLOWER_S 넘게 늘면 고르지 않습니다.
  3. 더 줄지 않을 때까지 반복합니다.

실행 (저장소 맨 위에서):
  python3 model/assign.py            # 결과를 data/processed/real/assignment.json에 저장
"""
from __future__ import annotations

import heapq
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from egress import load_network, load_params, simulate  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
MAX_EXTRA_M = 80.0  # 원래 게이트보다 더 걸어도 되는 거리
MAX_SLOWER_S = 60.0  # 전원 퇴장이 이만큼까지는 늦어져도 됨
GATE_NAMES = {"G-2-1": "서쪽 2-1문", "G-2-2": "북쪽 2-2문", "G-2-3": "동쪽 2-3문"}


def section_of(zone: str) -> str:
    """'Z2-S05-P2-C03' → 'Z2-S05' (좌석배치도의 구역 하나)"""
    return "-".join(zone.split("-")[:2])


def hall_distances(net, closed: frozenset[str] = frozenset()) -> dict[str, dict[str, float]]:
    """구역마다 각 게이트 홀까지 걷는 거리(m). 문이 모두 닫힌 게이트 홀(예: 닫아 둔 1층 문 쪽)은 배정 후보에서 뺍니다."""
    adj: dict[str, list[tuple[str, float]]] = {}
    for l in net.links:
        adj.setdefault(l.a, []).append((l.b, l.length_m))
        adj.setdefault(l.b, []).append((l.a, l.length_m))
    halls = sorted(n for n in adj if n.startswith("G-") and any(o.startswith("E-") and o not in closed for o, _ in adj[n]))
    out: dict[str, dict[str, float]] = {}
    for hall in halls:
        dist = {hall: 0.0}
        heap = [(0.0, hall)]
        while heap:
            d, node = heapq.heappop(heap)
            if d > dist[node]:
                continue
            for other, w in adj[node]:
                if other.startswith(("E-", "G-")) and other != hall or other == "OUT":
                    continue  # 다른 게이트·외부 문을 거쳐 가지 않음
                nd = d + w
                if nd < dist.get(other, math.inf):
                    dist[other] = nd
                    heapq.heappush(heap, (nd, other))
        for zone in net.zones:
            out.setdefault(section_of(zone), {})
            sec = out[section_of(zone)]
            sec[hall] = min(sec.get(hall, math.inf), dist.get(zone, math.inf))
    return out


def score(res) -> tuple[float, float]:
    """가장 긴 대기(초), 가장 긴 줄(명)"""
    return max(res.max_wait_s.values(), default=0.0), max(res.max_queue.values(), default=0.0)


def optimize(net, params, base: dict, log=print) -> dict:
    dists = hall_distances(net, frozenset(base.get("닫는_문", [])))
    sections = sorted(s for s in dists if any(net.zones[z] > 0 for z in net.zones if section_of(z) == s))
    nearest = {s: min(d, key=d.get) for s, d in dists.items()}
    base_res = simulate(net, params, base)
    base_wait, base_q = score(base_res)
    limit_finish = base_res.finish_s + MAX_SLOWER_S
    assign: dict[str, str] = {}
    cur_wait, cur_q, cur_finish = base_wait, base_q, base_res.finish_s
    log(f"시작: 가장 긴 대기 {cur_wait:.0f}초, 가장 긴 줄 {cur_q:.0f}명, 전원 퇴장 {cur_finish / 60:.1f}분")
    for it in range(40):
        best = None
        for sec in sections:
            now = assign.get(sec, nearest[sec])
            for hall, d in dists[sec].items():
                if hall == now or d > dists[sec][nearest[sec]] + MAX_EXTRA_M:
                    continue
                trial = {**assign, sec: hall}
                res = simulate(net, params, {**base, "구역_게이트": trial})
                if res.finish_s > limit_finish:
                    continue
                w, q = score(res)
                key = (round(w, 1), round(q, 1), res.finish_s)
                if (w < cur_wait - 0.5 or (abs(w - cur_wait) <= 0.5 and q < cur_q - 1)) and (best is None or key < best[0]):
                    best = (key, sec, hall, res)
        if best is None:
            break
        (w, q, fin), sec, hall, res = best
        assign[sec] = hall
        cur_wait, cur_q, cur_finish = w, q, fin
        log(f"{it + 1:2d}. {sec} → {GATE_NAMES.get(hall, hall)}: 가장 긴 대기 {w:.0f}초, 가장 긴 줄 {q:.0f}명, 전원 퇴장 {fin / 60:.1f}분")
    # 모든 판매 구역의 배정을 적어 둡니다(옮기지 않은 구역은 가장 가까운 게이트)
    full = {s: assign.get(s, nearest[s]) for s in sections}
    return {
        "기준_시나리오": base.get("설명", ""),
        "배정": full,
        "옮긴_구역": sorted(assign),
        "전": {"가장_긴_대기_초": round(base_wait), "가장_긴_줄_명": round(base_q), "전원_퇴장_분": round(base_res.finish_s / 60, 1)},
        "후": {"가장_긴_대기_초": round(cur_wait), "가장_긴_줄_명": round(cur_q), "전원_퇴장_분": round(cur_finish / 60, 1)},
        "조건": {"더_걸어도_되는_거리_m": MAX_EXTRA_M, "늦어져도_되는_시간_초": MAX_SLOWER_S},
    }


def main() -> None:
    data = ROOT / "data/processed/real"
    net = load_network(data)
    params = load_params(data / "params.json")
    result = optimize(net, params, params["scenarios"]["S0"])
    dest = data / "assignment.json"
    dest.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"저장: {dest.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
