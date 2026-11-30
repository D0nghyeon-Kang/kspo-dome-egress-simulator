"""공식 예정 종료에 맞춰 이전 동일 투어의 5분별 공원 순감소 곡선을 예측에 쓴다."""

import argparse
from datetime import datetime, timedelta
import hashlib
from statistics import mean, median

if __package__:
    from . import cho_population_tail as tail, compare_population as cp, end_history
else:
    import cho_population_tail as tail
    import compare_population as cp
    import end_history

FILE = tail.PRED / f"{tail.SHOW}.tour.json"
GRID = tuple(range(0, 91, 5))
BASE, LATE, TOUR = "기존 균등 출발", "후반 속도 보정", "같은 투어의 5분 곡선"


def monotone(values):
    """인접한 역전 구간의 평균을 합치는 동일 가중 단조회귀."""
    blocks = []
    for value in values:
        if not 0 <= value <= 1:
            raise ValueError("공원 순감소율의 범위를 확인하세요.")
        blocks.append((value, 1))
        while len(blocks) >= 2:
            left, n = blocks[-2]
            right, m = blocks[-1]
            if left / n <= right / m:
                break
            blocks[-2:] = [(left + right, n + m)]
    return [total / n for total, n in blocks for _ in range(n)]


def fit(history, tour, as_of):
    selected = [
        s
        for s in history
        if s["tour"] == tour and s["origin"] < as_of and s["available"] <= as_of
    ]
    if not selected:
        raise ValueError("해당 시점에 관측이 끝난 동일 투어 회차가 없습니다.")
    if len({s["origin"].date() for s in selected}) != len(selected):
        raise ValueError("같은 공연일이 두 번 포함됐습니다.")
    if any(tuple(m for m, _ in s["curve"]) != GRID for s in selected):
        raise ValueError("학습에는 온전한 0~90분 관측 곡선이 필요합니다.")
    pooled = monotone(
        [median(s["curve"][i][1] for s in selected) for i in range(len(GRID))]
    )
    return list(zip(GRID, pooled))


def session(workspace, label, tour, origin, as_of, outcome):
    if label == "1127_조용필":
        folder = workspace / "work/cho_1127_eval"
        source = next(
            r
            for r in tail.load(folder / "manifest.json")
            if r["filename"] == label + ".csv"
        )
        path = folder / source["filename"]
    else:
        folder = workspace / "work/cho_weekend" / label
        source = next(
            r
            for r in tail.load(folder / "sources.json")
            if r["local"] == f"team-{label}.csv"
        )
        path = folder / source.get("stored", source["local"])
    raw = path.read_bytes()
    if hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest() != source["blob"]:
        raise ValueError(f"인구 원본 해시 불일치 {label}")
    by_time = {}
    for r in end_history.records(path):
        if r["status"] != "ok" or r["area_cd"] != "POI127" or not r["ppltn_time"]:
            continue
        t, got = (
            datetime.fromisoformat(r[k]) for k in ("ppltn_time", "fetched_at_kst")
        )
        if (
            not origin - timedelta(minutes=5) <= t <= origin + timedelta(minutes=95)
            or not t <= got <= as_of
        ):
            continue
        if t.minute % 5 or t.second or t.microsecond:
            raise ValueError(f"5분 기준시각이 아닙니다 {t}")
        lo, hi = float(r["ppltn_min"]), float(r["ppltn_max"])
        if not 0 <= lo <= hi:
            raise ValueError(f"인구 범위 오류 {t}")
        if t not in by_time or by_time[t][0] < got:
            by_time[t] = (got, (t, lo, hi, (lo + hi) / 2))
    obs, missing = outcome([p for _, (_, p) in sorted(by_time.items())], origin)
    if missing or obs is None or None in obs["crossings"].values():
        raise ValueError(f"{label} 학습 가능 관측이 부족합니다.")
    return {
        "show": label,
        "tour": tour,
        "origin": origin,
        "available": max(x[0] for x in by_time.values()),
        "curve": [(m, f) for m, f, _ in obs["curve"]],
        "obs": obs,
        "source": source["blob"],
    }


def model(curve, marks=None):
    times = (
        marks if marks is not None else [cp.time_to(curve, k / 100) for k in (50, 90)]
    )
    if any(v is None for v in times):
        raise ValueError("예측 곡선에서 50%·90% 도달을 확인할 수 없습니다.")
    return {"50%_분": times[0], "90%_분": times[1], "곡선": curve}


def compare(models, origin, obs):
    rows = []
    for name, p in models.items():
        row = {
            "방법": name,
            "예측50_KST": tail.at(origin, p["50%_분"]),
            "예측90_KST": tail.at(origin, p["90%_분"]),
        }
        for level in (50, 90):
            observed = obs["crossings"][level] if obs else None
            error = p[f"{level}%_분"] - observed if observed is not None else None
            row.update(
                {
                    f"관측{level}_KST": tail.at(origin, observed)
                    if observed is not None
                    else None,
                    f"{level}_예측빼기관측_분": round(error, 5)
                    if error is not None
                    else None,
                    f"{level}_절대오차_분": round(abs(error), 5)
                    if error is not None
                    else None,
                }
            )
        row["곡선_MAE_%p"] = (
            round(
                100
                * mean(
                    abs(cp.model_frac_at(p["곡선"], m) - f) for m, f, _ in obs["curve"]
                ),
                5,
            )
            if obs and obs["drop"] > 0
            else None
        )
        rows.append(row)
    return rows


def baseline(condition):
    return model(
        list(enumerate(condition["곡선_분별_누적비율"])),
        [condition[f"{n}%_빠진_분"] for n in (50, 90)],
    )


def freeze(workspace, now):
    if __package__:
        from . import compare_cho_weekend as weekend, run_show
    else:
        import compare_cho_weekend as weekend
        import run_show
    labels = ["1127_조용필", "1128_조용필", tail.SHOW]
    shows = tail.load(tail.ROOT / "validation/shows.json")
    sessions = end_history.records(
        tail.ROOT / "data/raw/kopis_v1/kspo_dome_sessions.csv"
    )
    starts = [datetime.fromisoformat(shows[label]["시작"]) for label in labels]
    refs = [end_history.target_session(sessions, s, "조용필") for s in starts]
    if now >= starts[2] or any(origin is None for _, origin in refs):
        raise ValueError("공식 일정이 확인된 29일 공연 시작 전에만 고정할 수 있습니다.")
    originals = [
        weekend.frozen(tail.PRED / f"{label}.json", label, start)
        for label, start in zip(labels[1:], starts[1:])
    ]
    cutoff = datetime.fromisoformat(originals[0]["고정_시각"])
    first = session(workspace, labels[0], *refs[0], cutoff, weekend.population_outcome)
    c28 = tail.uniform(originals[0])
    duration = first["obs"]["crossings"][90] - first["obs"]["crossings"][50]
    historical_models = {
        BASE: baseline(c28),
        LATE: model(tail.stretch(c28, duration)[1]),
        TOUR: model(fit([first], refs[1][0], cutoff)),
    }
    second = session(workspace, labels[1], *refs[1], now, weekend.population_outcome)
    replay = compare(historical_models, second["origin"], second["obs"])
    target = tail.uniform(originals[1])
    prior = weekend.frozen(tail.FILE, tail.SHOW, starts[2])
    if prior["기존회차예측_SHA256"] != tail.digest(tail.PRED / f"{tail.SHOW}.json"):
        raise ValueError("이전 보정에 사용한 원본 예측이 다릅니다.")
    fitted = model(fit([first, second], refs[2][0], now))
    models = {
        BASE: baseline(target),
        LATE: model(prior["후반보정_누적곡선_경과분_비율"]),
        TOUR: fitted,
    }
    result = {
        "회차": tail.SHOW,
        "고정_시각": now.isoformat(sep=" ", timespec="seconds"),
        "공식예정종료_KST": refs[2][1].strftime(cp.TIME_FMT),
        "투어ID": refs[2][0],
        "학습": [
            {
                "회차": d["show"],
                "공식예정종료_KST": str(d["origin"]),
                "마지막사용자료_조회시각_KST": str(d["available"]),
                "원본_git_blob": d["source"],
            }
            for d in (first, second)
        ],
        "방법": "동일 투어의 이전 공연을 공식 예정 종료에 맞추고, 0~90분의 5분별 공원 순감소율 중앙값에 동일 가중 단조회귀를 적용",
        "주지표": "공식 종료 기준 90% 도달 시계시각 절대오차(분). 보조 지표는 50% 도달 오차 및 19개 5분 시각의 순감소율 MAE(%p).",
        "기존예측_SHA256": tail.digest(tail.PRED / f"{tail.SHOW}.json"),
        "후반보정_SHA256": tail.digest(tail.FILE),
        "28일_순차재현": replay,
        "예측": models,
        "사전예측표": compare(models, refs[2][1], None),
    }
    run_show.save_prediction(FILE, result, per_show=True)


def report(out, record, origin, obs, write_csv):
    if (
        datetime.fromisoformat(record["공식예정종료_KST"]) != origin
        or record["기존예측_SHA256"] != tail.digest(tail.PRED / f"{tail.SHOW}.json")
        or record["후반보정_SHA256"] != tail.digest(tail.FILE)
    ):
        raise ValueError("동결된 비교 기준과 현재 파일이 다릅니다.")
    replay = record["28일_순차재현"]
    scores = compare(record["예측"], origin, obs)
    write_csv(out / "28일_이전회차만_재현검증.csv", replay)
    write_csv(out / "29일_공원순감소_세방법_비교.csv", scores)

    def number(value):
        return f"{value:.2f}" if value is not None else "대기"

    lines = [
        "## 같은 투어의 5분 관측으로 예측한 공원 순감소",
        "",
        "27일 자료만으로 28일을 다시 예측했다. 후반 보정의 계수도 27일 자료만으로 다시 계산했다. 28일 결과를 이미 본 뒤 설계한 재현 검증이며 평가 회차는 하나다. 관측은 두 날짜 모두 공식 예정 종료를 기준으로 정규화했다.",
        "",
        "| 방법 | 28일 50% 절대오차(분) | 28일 90% 절대오차(분) | 28일 곡선 MAE(%p) |",
        "|---|---:|---:|---:|",
    ]
    for r in replay:
        lines.append(
            f"| {r['방법']} | {number(r['50_절대오차_분'])} | {number(r['90_절대오차_분'])} | {number(r['곡선_MAE_%p'])} |"
        )
    lines += [
        "",
        "29일은 27·28일의 각 5분 시각별 순감소율 중앙값을 구하고, 감소율이 잠시 되돌아가는 구간을 평균해 누적 예측 곡선을 만들었다. 공식 예정 종료 19:10에 맞춘 세 방법을 같은 관측과 비교한다.",
        "",
        "| 방법 | 29일 50% 예측 | 29일 90% 예측 | 90% 절대오차(분) | 곡선 MAE(%p) |",
        "|---|---|---|---:|---:|",
    ]
    for r in scores:
        lines.append(
            f"| {r['방법']} | {r['예측50_KST'][11:]} | {r['예측90_KST'][11:]} | {number(r['90_절대오차_분'])} | {number(r['곡선_MAE_%p'])} |"
        )
    if all(r["90_절대오차_분"] is not None for r in scores):
        best = min(r["90_절대오차_분"] for r in scores)
        names = [r["방법"] for r in scores if r["90_절대오차_분"] == best]
        label = " · ".join(names)
        lines += [
            "",
            f"29일 90% 관측 시각은 {scores[0]['관측90_KST'][11:]}이다. 가장 가까운 방법은 {label}이며 시각 차이는 {best:.2f}분이다.",
        ]
    lines += [
        "",
        "[28일 재현 검증](28일_이전회차만_재현검증.csv) · [29일 세 방법 비교](29일_공원순감소_세방법_비교.csv)",
        "",
    ]
    return lines


if __name__ == "__main__":
    from pathlib import Path

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=tail.ROOT.parents[2])
    args = parser.parse_args()
    if FILE.exists():
        parser.exit(message=f"이미 고정한 예측 {FILE}\n")
    freeze(args.workspace, datetime.now(tail.KST).replace(tzinfo=None))
    print(FILE)
