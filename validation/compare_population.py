"""실측(서울시 실시간 인구) 퇴장 곡선과 계산 모델의 퇴장 곡선을 겹쳐 비교합니다.

실측: collector가 모은 data/raw/population/<label>.csv (올림픽공원 POI127, 5분 단위, 500명 단위 범위)
계산: model/egress.py 시나리오 결과 (외부 문을 나간 누적 인원)

비교 방법
- 실측 곡선: 공연 종료 시각의 인구(기준)에서 종료 후 최저 인구까지 줄어든 양을 '퇴장 인원'으로 보고,
  시간마다 그중 몇 %가 빠졌는지 계산합니다. 인구는 범위(최소~최대)의 가운데 값을 씁니다.
- 계산 곡선: 외부 문을 나간 누적 비율을 '공원 밖까지 걷는 시간'(--walk-min)만큼 늦춥니다.
  (실시간 인구는 올림픽공원 전체 단위라 문을 나와도 공원 안에 있으면 줄지 않습니다)
- 결과: 50%·90%가 빠진 시각(종료 후 분), 빠진 인원, 두 곡선 차이, 그래프

한계: 실측은 공원 전체의 통신사 추정값이라 공연 관객이 아닌 방문객도 섞여 있고, 500명 단위입니다.
ppltn_time(데이터 기준 시각)을 쓰므로 수집 지연(약 30분)은 이미 빠져 있습니다.

사용법
  python3 validation/compare_population.py --show 1120_로이킴            # shows.json의 종료 시각 사용
  python3 validation/compare_population.py --population data/raw/population/1120_로이킴.csv \\
      --end "2026-11-20 22:40" --scenario S0
  --end를 빼면 인구가 가장 크게 줄기 시작한 시각을 종료 시각으로 추정합니다(결과에 '추정' 표시).
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "model"))
import egress  # noqa: E402

TIME_FMT = "%Y-%m-%d %H:%M"


# ---------------------------------------------------------------- 실측

def read_population(path: Path) -> list[tuple[datetime, float, float, float]]:
    """(데이터 시각, 최소, 최대, 가운데)를 시각 순으로. 같은 시각은 한 번만, 오류 행은 뺍니다."""
    seen: dict[datetime, tuple[float, float]] = {}
    with path.open(encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            if row.get("status", "ok") != "ok" or not row.get("ppltn_time") or not row.get("ppltn_min"):
                continue
            t = datetime.strptime(row["ppltn_time"].strip()[:16], TIME_FMT)
            seen[t] = (float(row["ppltn_min"]), float(row["ppltn_max"]))
    return [(t, lo, hi, (lo + hi) / 2) for t, (lo, hi) in sorted(seen.items())]


def estimate_end(points, window_min: int = 15) -> datetime:
    """공연 종료 시각 추정: 앞으로 window_min 동안 인구가 가장 많이 준 구간을 찾고,
    거기서 거꾸로 거슬러 올라가 인구가 줄기 시작한 첫 시각을 종료 시각으로 봅니다."""
    best_i, best_drop = 0, -1.0
    for i, (t, _, _, mid) in enumerate(points):
        later = [m for (u, _, _, m) in points[i:] if u <= t + timedelta(minutes=window_min)]
        drop = mid - min(later)
        if drop > best_drop:
            best_i, best_drop = i, drop
    i = best_i
    while i > 0 and points[i - 1][3] > points[i][3]:
        i -= 1
    return points[i][0]


def smooth(points):
    """가운데 값에 3점 중앙값 필터: 한 번 튀는 값(예: 갑자기 2,000명 줄었다 다시 오르는 칸)을 누름."""
    mids = [p[3] for p in points]
    out = []
    for i, p in enumerate(points):
        w = sorted(mids[max(0, i - 1): i + 2])
        out.append((p[0], p[1], p[2], w[len(w) // 2]))
    return out


def concurrent_cutoff(info: dict, end: datetime) -> datetime | None:
    """shows.json의 동시_행사_종료(같은 공원 다른 공연 종료)를 비교 끝으로 씀.
    이 공연 종료 30분 안에 끝나면 두 관객을 나눌 수 없어 자르지 않음(그 회차는 섞인 채 참고용으로만 봄)."""
    text = info.get("동시_행사_종료")
    if not text:
        return None
    cutoff = datetime.strptime(text, TIME_FMT)
    return cutoff if cutoff > end + timedelta(minutes=30) else None


def observed_curve(points, end: datetime, horizon_min: int, cutoff: datetime | None = None):
    """종료 후 분 → 빠진 비율. 기준은 종료 시각 직전 값, 바닥은 종료 60분 뒤~horizon 구간의 중앙값
    (없으면 종료 후 최저값). 튀는 값은 3점 중앙값으로 누름.
    cutoff: 같은 공원의 다른 공연(예: 올림픽홀)이 끝나는 시각. 그 뒤 관측은 다른 관객이 섞이므로 버리고,
    바닥도 그 앞에서만 잡는다(그 공연 관객 퇴장이 이 공연의 '빠진 인원'으로 잡히지 않게)."""
    points = smooth(points)
    before = [p for p in points if p[0] <= end]
    last = end + timedelta(minutes=horizon_min)
    after = [p for p in points if end <= p[0] <= last and (cutoff is None or p[0] < cutoff)]
    if not before or len(after) < 2:
        raise ValueError("종료 시각 앞뒤의 실측 데이터가 부족합니다. --end와 수집 구간을 확인하세요.")
    base = before[-1][3]
    tail = sorted(p[3] for p in after if p[0] >= end + timedelta(minutes=60))
    floor = tail[len(tail) // 2] if len(tail) >= 3 else min(p[3] for p in after)
    drop = base - floor
    curve = []
    for t, _, _, mid in after:
        frac = 0.0 if drop <= 0 else min(1.0, max(0.0, (base - mid) / drop))
        curve.append(((t - end).total_seconds() / 60, frac, mid))
    return {"base": base, "floor": floor, "drop": drop, "curve": curve}


def time_to(curve: list[tuple[float, float]], level: float) -> float | None:
    """(분, 비율) 곡선이 처음 level에 닿는 분 (사이는 직선으로 이음)."""
    prev = None
    for m, f in curve:
        if f >= level:
            if prev is None or f == prev[1]:
                return m
            return prev[0] + (level - prev[1]) * (m - prev[0]) / (f - prev[1])
        prev = (m, f)
    return None


# ---------------------------------------------------------------- 계산

def model_curve(data_dir: Path, scenario_name: str, walk_min: float, params=None, *, profile=None, net=None):
    """net: 폭을 바꿔 보는 것처럼 연결 자료를 고쳐서 계산할 때만 넘깁니다(없으면 data_dir에서 읽음)."""
    if params is None:
        params = egress.load_params(data_dir / "params.json")
    scenario = params["scenarios"][scenario_name]
    if profile is not None:
        scenario = {**scenario, "premove_profile": profile}
    res = egress.simulate(net or egress.load_network(data_dir), params, scenario)
    return res, park_curve(res, params["dt_s"], walk_min, scenario.get("공원_체류_분"))


def park_curve(res, dt, walk_min, dwell=None):
    """Map door crossings to the park signal with the same walking assumption in every comparison."""
    steps = int(res.finish_s // dt) + 1
    per_step = [0.0] * steps
    for series in res.door_out_by_step.values():
        for step, v in series.items():
            per_step[step] += v
    if dwell:
        # 정체 모델: 문을 나선 뒤 공원을 벗어나기까지 걸리는 시간이 사람마다 다르다고 봄(dwell[0]~dwell[1]분에 고르게).
        # 문을 나선 시각별 인원에 이 분포를 겹쳐 '공원을 벗어난 누적 비율'을 만든다.
        lo, hi = (60 * float(v) for v in dwell)
        span = max(hi - lo, 1e-9)
        out = [(lo / 60, 0.0)]
        for k in range(1, int((steps * dt + hi) // dt) + 2):
            t = k * dt
            left = sum(v * min(1.0, max(0.0, (t - (i + 1) * dt - lo) / span)) for i, v in enumerate(per_step) if v)
            if t > lo:
                out.append((t / 60, left / res.total_people))
        return out
    cum, run = [], 0.0
    for i, v in enumerate(per_step):
        run += v
        cum.append(((i + 1) * dt / 60 + walk_min, run / res.total_people))
    return [(walk_min, 0.0)] + cum


def model_frac_at(curve, minute: float) -> float:
    if minute <= curve[0][0]:
        return 0.0
    for (m0, f0), (m1, f1) in zip(curve, curve[1:]):
        if m0 <= minute <= m1:
            return f0 + (f1 - f0) * (minute - m0) / (m1 - m0) if m1 > m0 else f1
    return 1.0


# ---------------------------------------------------------------- 비교

def compare(points, end: datetime, end_estimated: bool, data_dir: Path, scenario: str, walk_min: float, horizon_min: int,
            cutoff: datetime | None = None):
    obs = observed_curve(points, end, horizon_min, cutoff)
    params = egress.load_params(data_dir / "params.json")
    sc = params["scenarios"][scenario]
    res, mcurve = model_curve(data_dir, scenario, walk_min, params)
    rows = []
    for m, f, mid in obs["curve"]:
        rows.append({"종료_후_분": round(m, 1), "실측_빠진_비율": round(f, 3), "계산_빠진_비율": round(model_frac_at(mcurve, m), 3), "실측_인구_가운데": mid})
    ocurve = [(minute, fraction) for minute, fraction, _ in obs["curve"]]
    mae = sum(abs(r["실측_빠진_비율"] - r["계산_빠진_비율"]) for r in rows) / len(rows)

    def rnd(x):
        return None if x is None else egress.round1(x)

    o50, o90 = time_to(ocurve, 0.5), time_to(ocurve, 0.9)
    m50, m90 = time_to(mcurve, 0.5), time_to(mcurve, 0.9)
    summary = {
        "종료_시각": end.strftime(TIME_FMT),
        "종료_시각_추정": end_estimated,
        "비교_끝": None if cutoff is None else f"{cutoff.strftime(TIME_FMT)} (동시 공연 종료, 그 뒤 관측은 뺌)",
        "시나리오": scenario,
        "출발_범위_분": [0, 0] if sc.get("동시_출발") else sc.get("premove_min", params["premove_min"]),
        "공원_밖까지_도보_분(가정)": walk_min,
        "실측": {"종료_시_인구": obs["base"], "종료_후_최저_인구": obs["floor"], "빠진_인원": obs["drop"],
                 "50%_빠진_분": rnd(o50), "90%_빠진_분": rnd(o90)},
        "계산": {"관객_수": round(res.total_people), "50%_빠진_분": rnd(m50), "90%_빠진_분": rnd(m90),
                 "전원_퇴장_분(문 기준)": egress.round1(res.finish_s / 60)},
        "차이": {
            "빠진_인원_비율(실측÷관객)": round(obs["drop"] / res.total_people, 2) if res.total_people else None,
            "90%_시각_차이_분(계산−실측)": rnd(m90 - o90) if (m90 is not None and o90 is not None) else None,
            "곡선_평균_차이": round(mae, 3),
        },
        "종료_시각_메모": "추정값: 공원 인구가 줄기 시작한 시각이라 실제 종료보다 5~10분 늦을 수 있습니다. 실제 종료 시각을 --end로 넣으세요." if end_estimated else "입력한 종료 시각",
        "주의": "실측은 올림픽공원 전체 인구(500명 단위)이며 공연 관객이 아닌 방문객이 섞여 있습니다. 문별 결과가 아니라 전체 퇴장 속도만 비교합니다.",
    }
    return summary, rows, mcurve


def write_outputs(summary, rows, mcurve, out_dir: Path, title: str) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    with (out_dir / "compare.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib import font_manager

        for name in ("NanumGothic", "Noto Sans CJK KR", "Noto Sans KR", "AppleGothic", "Malgun Gothic"):
            if any(name in f.name for f in font_manager.fontManager.ttflist):
                plt.rcParams["font.family"] = name
                break
        fig, ax = plt.subplots(figsize=(7, 4))
        mplot = mcurve + [(max(mcurve[-1][0], rows[-1]["종료_후_분"]), 1.0)]
        ax.plot([m for m, _ in mplot], [f * 100 for _, f in mplot], color="#1f2937", label="계산 (문 퇴장 + 공원 밖 도보)")
        ax.plot([r["종료_후_분"] for r in rows], [r["실측_빠진_비율"] * 100 for r in rows], "o-", color="#d64545", label="실측 (실시간 인구)")
        ax.set_xlabel("공연 종료 후 (분)")
        ax.set_ylabel("빠져나간 비율 (%)")
        ax.set_ylim(0, 105)
        ax.grid(alpha=0.3)
        ax.legend(loc="lower right")
        ax.set_title(title)
        fig.tight_layout()
        fig.savefig(out_dir / "compare.png", dpi=150)
        plt.close(fig)
    except ImportError:
        pass


def main() -> None:
    ap = argparse.ArgumentParser(description="실측 인구 곡선과 계산 곡선 비교")
    ap.add_argument("--show", help="공연 라벨 (예: 1120_로이킴). 실측 파일과 종료 시각을 validation/shows.json에서 찾음")
    ap.add_argument("--population", help="collector가 만든 CSV (--show 대신)")
    ap.add_argument("--end", help='공연 종료 시각 "YYYY-MM-DD HH:MM" (없으면 추정)')
    ap.add_argument("--data", default="data/processed/real")
    ap.add_argument("--scenario", help="공연의 기본 시나리오를 재지정 (개별 CSV 기본값 S0)")
    ap.add_argument("--walk-min", type=float, default=5.0, help="외부 문에서 공원 밖까지 걷는 시간(분, 가정)")
    ap.add_argument("--horizon-min", type=int, default=90, help="종료 후 몇 분까지 볼지")
    ap.add_argument("--cutoff", help='같은 공원 다른 공연의 종료 시각 "YYYY-MM-DD HH:MM". 그 뒤 관측은 비교에서 뺌 (shows.json 동시_행사_종료)')
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    info = {}
    if args.show:
        args.population = args.population or str(ROOT / "data" / "raw" / "population" / f"{args.show}.csv")
        info = json.loads((Path(__file__).parent / "shows.json").read_text(encoding="utf-8")).get(args.show, {})
        args.end = args.end or info.get("종료")
        args.cutoff = args.cutoff or info.get("동시_행사_종료")
    if not args.population:
        raise SystemExit("--show 또는 --population을 넣어 주세요.")
    label = Path(args.population).stem
    out = Path(args.out or f"results/validation/{label}")
    scenario = args.scenario or info.get("시나리오", "S0")
    if info.get("검증_제외_사유"):
        summary = {"공연": args.show, "시나리오": scenario, "검증_상태": "제외", "사유": info["검증_제외_사유"]}
        out.mkdir(parents=True, exist_ok=True)
        (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        for generated in ("compare.csv", "compare.png"):
            (out / generated).unlink(missing_ok=True)
        print(f"{args.show} 검증 제외 · {summary['사유']}")
        return
    points = read_population(Path(args.population))
    if len(points) < 4:
        raise SystemExit(f"실측 데이터가 {len(points)}건뿐이라 비교할 수 없습니다.")
    end = datetime.strptime(args.end, TIME_FMT) if args.end else estimate_end(points)
    cutoff = concurrent_cutoff({"동시_행사_종료": args.cutoff}, end)
    if args.cutoff and cutoff is None:
        print(f"동시 공연이 종료 30분 안에 끝나 관객이 섞입니다({args.cutoff}). 섞인 채로 비교하고, 결과는 참고용으로만 씁니다.")
    summary, rows, mcurve = compare(points, end, not args.end, Path(args.data), scenario, args.walk_min, args.horizon_min, cutoff)
    write_outputs(summary, rows, mcurve, out, f"{label} 퇴장 곡선 비교 ({scenario})")
    print(json.dumps({k: summary[k] for k in ("종료_시각", "종료_시각_추정", "실측", "계산", "차이")}, ensure_ascii=False, indent=1))
    print(f"저장: {out}")


if __name__ == "__main__":
    main()
