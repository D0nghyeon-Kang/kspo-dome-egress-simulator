"""정체 모델의 가정값을 하나씩 바꿔, 결과가 얼마나 달라지는지 표로 만듭니다.

  python3 validation/sensitivity.py            → docs/정체모델_민감도.md
  python3 validation/sensitivity.py --dry-run  → 파일을 쓰지 않고 화면에만 출력

정체 모델 시나리오(로이킴 J1120, 조용필 J1127)에서 한 번에 가정 하나만 바꾸고 나머지는 그대로 둡니다.
바꾸는 범위는 '이 정도는 틀릴 수 있다'고 본 값이며 실측 범위가 아닙니다. 가정 두 개가 함께 틀린 경우는 보지 않습니다.
로이킴은 실측 인구(11/21·11/22)와의 평균 차이도 함께 냅니다(점수 계산은 run_show.py와 같음).
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
from datetime import datetime
from pathlib import Path

if __package__:
    from . import compare_population as cp
    from .departure_profiles import SCORE_MIN, WALK_MIN
else:
    import compare_population as cp
    from departure_profiles import SCORE_MIN, WALK_MIN

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data/processed/real"
SHOWS = ROOT / "validation/shows.json"
POPULATION = ROOT / "data/raw/population"
OUT = ROOT / "docs/정체모델_민감도.md"
HORIZON_MIN = 90  # run_show.py와 같은 값
GATE_21 = ("E-1", "E-2", "E-3")
RUNS = [("로이킴", "J1120", ["1121_로이킴", "1122_로이킴"]), ("조용필", "J1127", [])]


# ---------------------------------------------------------------- 가정을 바꾸는 방법

def keep(sc, net):
    pass


def jam(key, value):
    def patch(sc, net):
        sc["정체_모델"][key] = value
    return patch


def aisle(mult, floors):
    def patch(sc, net):
        rate = sc["정체_모델"]["좌석_통로_명_초"]
        for f in floors:
            rate[f] = rate[f] * mult
    return patch


def premove(lo, hi):
    def patch(sc, net):
        sc["premove_min"] = [lo, hi]
    return patch


def station(share):
    """올림픽공원역으로 가는 비율을 바꾸고, 나머지 목적지는 지금 비율대로 나눠 합을 그대로 둡니다."""
    def patch(sc, net):
        dests = sc["정체_모델"]["목적지"]
        total = sum(d["비율"] for d in dests)
        rest = total - dests[0]["비율"]
        for d in dests[1:]:
            d["비율"] = d["비율"] * (total - share) / rest
        dests[0]["비율"] = share
    return patch


def dwell(lo, hi):
    def patch(sc, net):
        sc["공원_체류_분"] = [lo, hi]
    return patch


def width(kind, value):
    def patch(sc, net):
        for link in net.links:
            if kind(link):
                link.width_m = value
    return patch


def _ends(link, a, b):
    return link.a.startswith(a) and link.b.startswith(b) or link.a.startswith(b) and link.b.startswith(a)


def floor_stair(link):
    return link.kind == "계단" and (link.a.startswith("FX-") or link.b.startswith("FX-"))


def hall_approach(link):
    return _ends(link, "C-", "G-")


def corridor(link):
    return link.a.startswith("C-") and link.b.startswith("C-")


def door(link):
    return link.kind == "문"


def bowl_exit(link):
    return _ends(link, "P2-", "C-") or _ends(link, "S3-", "C-")


# (가정, 기본값 설명, [(바꾼 값, 바꾸는 방법), ...])
VARIATIONS = [
    ("일어나는 시간대", "종료 후 0~5분", [("0~2분", premove(0, 2)), ("0~10분", premove(0, 10))]),
    ("2·3층 좌석 통로", "구역당 2층 0.8·3층 0.75명/초", [("절반", aisle(0.5, "23")), ("1.5배", aisle(1.5, "23")), ("2배(통로 2곳 수준)", aisle(2, "23"))]),
    ("플로어 블록 통로", "블록당 3.1명/초", [("절반", aisle(0.5, "1")), ("2배", aisle(2, "1"))]),
    ("줄 선 사람의 밀도", "3명/㎡", [("2명/㎡", jam("대기_밀도_명_m2", 2.0)), ("4명/㎡", jam("대기_밀도_명_m2", 4.0)), ("5명/㎡", jam("대기_밀도_명_m2", 5.0))]),
    ("문 밖 거리 반영", "25%", [("0%(건물 안 거리만)", jam("문밖_가중", 0.0)), ("10%", jam("문밖_가중", 0.1)), ("50%", jam("문밖_가중", 0.5)), ("100%", jam("문밖_가중", 1.0))]),
    ("올림픽공원역 이용 비율", "60%", [("45%", station(45)), ("75%", station(75))]),
    ("플로어→2층 계단실 폭", "4.8m", [("2.4m", width(floor_stair, 2.4)), ("7.2m", width(floor_stair, 7.2))]),
    ("게이트 홀 앞 복도 폭", "8m", [("5m", width(hall_approach, 5.0)), ("11m", width(hall_approach, 11.0))]),
    ("2층 복도 폭", "5m", [("3.5m", width(corridor, 3.5)), ("6.5m", width(corridor, 6.5))]),
    ("관중석 출입구·3층 계단 폭", "2.4m", [("1.8m", width(bowl_exit, 1.8)), ("3.0m", width(bowl_exit, 3.0))]),
    ("바깥 문 한 곳 폭", "2.35m", [("1.8m", width(door, 1.8)), ("3.0m", width(door, 3.0))]),
    ("공원 체류", "문을 나선 뒤 5~35분", [("0~30분", dwell(0, 30)), ("5~25분", dwell(5, 25)), ("10~40분", dwell(10, 40)), ("5~45분", dwell(5, 45))]),
]


# ---------------------------------------------------------------- 계산

def place(key: str) -> str:
    """선 이름(A→B)을 사람이 읽는 곳 이름으로."""
    a, b = key.split("→")
    if a.startswith("FX-"):
        return f"플로어→{b[2:]}문 계단실" if b.startswith("G-2-") else "플로어→2층 복도 계단실" if b.startswith("C-") else "플로어→1층 문 통로"
    if a.startswith("C-") and b.startswith("G-"):
        return f"{b[2:]}문 게이트 홀 앞 복도"
    if a.startswith("G-") and b.startswith("E-"):
        return f"{a[2:]}문 앞"
    if a.startswith("C-") and b.startswith("C-"):
        return "2층 복도"
    if a.startswith("P2-"):
        return "2층 관중석 출입구"
    if a.startswith("S3-"):
        return "3층 계단"
    if a.startswith("Z"):
        return "좌석 통로"
    return key


def observations(labels: list[str]) -> dict:
    """공연 라벨 → 실측 누적 곡선의 (분, 비율) 점들. 종료 시각이 없거나 파일이 없으면 뺍니다."""
    shows = json.loads(SHOWS.read_text(encoding="utf-8"))
    out = {}
    for label in labels:
        info, path = shows.get(label) or {}, POPULATION / f"{label}.csv"
        if not info.get("종료") or not path.exists():
            continue
        end = datetime.strptime(info["종료"], cp.TIME_FMT)
        obs = cp.observed_curve(cp.read_population(path), end, HORIZON_MIN, cp.concurrent_cutoff(info, end))
        out[label] = [(m, f) for m, f, _ in obs["curve"] if 0 <= m <= SCORE_MIN]
    return out


def measure(params: dict, net, scenario: str, patch, observed: dict) -> dict:
    """가정 하나를 바꾼 계산 한 번. params와 net은 건드리지 않습니다(복사본을 고침)."""
    params, net = copy.deepcopy(params), copy.deepcopy(net)
    patch(params["scenarios"][scenario], net)
    res, curve = cp.model_curve(DATA_DIR, scenario, WALK_MIN, params, net=net)
    by_minute = [(float(m), round(cp.model_frac_at(curve, m), 4)) for m in range(0, int(curve[-1][0]) + 2)]  # 예측 고정과 같은 1분 간격
    queue = max(res.max_queue.items(), key=lambda kv: kv[1], default=None)  # 줄이 한 번도 서지 않으면 비어 있음
    wait = max(res.max_wait_s.items(), key=lambda kv: kv[1], default=None)
    return {
        "전원_퇴장_분": res.finish_s / 60, "90%_퇴장_분": res.t90_s / 60,
        "2-1문_비율": sum(res.door_counts.get(d, 0) for d in GATE_21) / sum(res.door_counts.values()),
        "가장_긴_줄": (place(queue[0]), queue[1]) if queue else None, "가장_긴_대기": (place(wait[0]), wait[1]) if wait else None,
        "공원_50%_분": cp.time_to(curve, .5), "공원_90%_분": cp.time_to(curve, .9),
        "오차": {label: 100 * sum(abs(cp.model_frac_at(by_minute, m) - f) for m, f in pts) / len(pts) for label, pts in observed.items()},
    }


def run(scenario: str, labels: list[str], variations=VARIATIONS) -> dict:
    params = cp.egress.load_params(DATA_DIR / "params.json")
    net = cp.egress.load_network(DATA_DIR)
    observed = observations(labels)
    base = measure(params, net, scenario, keep, observed)
    groups = [(name, default, [(value, measure(params, net, scenario, patch, observed)) for value, patch in variants])
              for name, default, variants in variations]
    return {"기본": base, "가정별": groups, "실측": list(observed)}


# ---------------------------------------------------------------- 표

def _clock(seconds: float) -> str:
    seconds = round(seconds)
    return f"{seconds // 60}분 {seconds % 60:02d}초" if seconds >= 60 else f"{seconds}초"


def _day(label: str) -> str:
    return f"{int(label[:2])}/{int(label[2:4])}"


def _min(x: float) -> str:
    return f"{cp.egress.round1(x):.1f}"  # run_show·화면과 같은 반올림(.5는 올림)


def _row(name: str, value: str, m: dict, labels: list[str]) -> str:
    cells = [name, value, _min(m["전원_퇴장_분"]), _min(m["90%_퇴장_분"]), f"{100 * m['2-1문_비율']:.0f}%",
             f"{m['가장_긴_줄'][0]} {round(m['가장_긴_줄'][1]):,}명" if m["가장_긴_줄"] else "줄 없음",
             f"{m['가장_긴_대기'][0]} {_clock(m['가장_긴_대기'][1])}" if m["가장_긴_대기"] else "줄 없음",
             _min(m["공원_50%_분"]), _min(m["공원_90%_분"])] + [f"{m['오차'][label]:.1f}" for label in labels]
    return "| " + " | ".join(cells) + " |"


def _span(values: list[float], unit: str) -> str:
    """가장 작은 값~가장 큰 값. 분은 소수 첫째 자리, 비율(%)은 정수."""
    show = (lambda v: f"{100 * v:.0f}") if unit == "%" else _min
    lo, hi = show(min(values)), show(max(values))
    return f"{lo}{unit}" if lo == hi else f"{lo}~{hi}{unit}"


def _movers(result: dict, key: str, unit: str, top: int = 3) -> str:
    """결과(key)를 가장 크게 움직이는 가정 몇 개를 범위와 함께."""
    spans = []
    for name, _, variants in result["가정별"]:
        values = [result["기본"][key]] + [m[key] for _, m in variants]
        spans.append((max(values) - min(values), name, _span(values, unit)))
    spans.sort(key=lambda s: -s[0])
    return ", ".join(f"{name}({span})" for _, name, span in spans[:top] if "~" in span)  # 반올림해도 차이가 남는 것만


def table(artist: str, scenario: str, result: dict) -> str:
    labels, base = result["실측"], result["기본"]
    head = ["가정", "값", "전원 퇴장(분)", "90% 퇴장(분)", "2-1문", "가장 긴 줄", "가장 오래 기다린 곳", "공원 50%(분)", "공원 90%(분)"]
    head += [f"{_day(label)} 실측과 차이(%p)" for label in labels]
    lines = [f"## {artist} ({scenario})", "", "### 가정별로 결과가 움직이는 범위", "",
             "기본값과 바꾼 값을 모두 넣었을 때 가장 작은 값~가장 큰 값입니다. 범위가 넓을수록 그 가정이 결과를 좌우합니다.", "",
             "| 가정 (기본값) | 전원 퇴장 | 2-1문 비율 | 공원 인구 90% 감소 |", "|---|---|---|---|"]
    for name, default, variants in result["가정별"]:
        rows = [base] + [m for _, m in variants]
        lines.append(f"| {name} ({default}) | {_span([m['전원_퇴장_분'] for m in rows], '분')} | "
                     f"{_span([m['2-1문_비율'] for m in rows], '%')} | {_span([m['공원_90%_분'] for m in rows], '분')} |")
    lines += ["", f"- 전원 퇴장 시각을 가장 크게 움직이는 가정: {_movers(result, '전원_퇴장_분', '분')}",
              f"- 2-1문 비율을 움직이는 가정: {_movers(result, '2-1문_비율', '%')}",
              f"- 공원 인구 90% 감소 시각을 가장 크게 움직이는 가정: {_movers(result, '공원_90%_분', '분')}"]
    lines += ["", "### 전체 표", "", "| " + " | ".join(head) + " |", "|" + "---|" * len(head), _row("**기본**", "", base, labels)]
    for name, default, variants in result["가정별"]:
        lines += [_row(f"{name} (기본 {default})" if i == 0 else "", value, m, labels) for i, (value, m) in enumerate(variants)]
    return "\n".join(lines)


INTRO = """# 정체 모델 가정 민감도

`python3 validation/sensitivity.py`가 만드는 문서입니다. 손으로 고치지 말고 다시 만드세요.

정체 모델(로이킴 `J1120`, 조용필 `J1127`)의 값은 대부분 가정입니다. 가정을 하나씩 바꿔 계산해, 어느 숫자를 믿어도 되고 어느 숫자는 가정에 따라 달라지는지 봅니다.

- 한 번에 가정 하나만 바꿉니다. 두 가정이 함께 틀린 경우는 보지 않았습니다.
- 바꾼 범위는 "이 정도는 틀릴 수 있다"고 본 값이지 실측 범위가 아닙니다.
- **전원 퇴장·90% 퇴장**은 공연장 바깥 문을 나서는 시각, **공원 50%·90%**는 올림픽공원 인구 감소(문을 나선 뒤 공원에 머무는 시간 포함)입니다.
- **가장 긴 줄**은 한 곳에 가장 많이 선 인원, **가장 오래 기다린 곳**은 한 사람이 가장 오래 기다린 시간입니다.
- **실측과 차이**는 종료 후 60분까지 각 관측 시각의 |계산 누적 비율 − 실측 누적 비율| 평균입니다(로이킴만). 공원 체류 5~35분은 이 두 회차에 맞춘 값이라, 차이가 작다는 것이 다른 가정이 맞다는 뜻은 아닙니다.
- 플로어에서 2층으로 올라가는 계단실 연결 자체가 가정입니다(도면에서 위치만 확인). 폭만 바꿔 보았고 연결이 없는 경우는 넣지 않았습니다.
"""


def main() -> None:
    ap = argparse.ArgumentParser(description="정체 모델 가정 민감도 표")
    ap.add_argument("--dry-run", action="store_true", help="파일을 쓰지 않고 화면에만 출력")
    args = ap.parse_args()
    text = INTRO + "\n" + "\n\n".join(table(artist, scenario, run(scenario, labels)) for artist, scenario, labels in RUNS) + "\n"
    text = text.replace("~", "\\~")  # GitHub에서 물결표 두 개 사이가 취소선으로 보이지 않게
    if args.dry_run:
        sys.stdout.write(text)
        return
    OUT.write_text(text, encoding="utf-8")
    print(f"저장: {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
