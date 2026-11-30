"""Estimate Olympic Park Station vs parking demand on matching post-concert windows."""

from __future__ import annotations

import csv
import json
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUTPUT = DATA / "processed/subway/공연별_역차량비중.csv"
PROFILES = ROOT / "web/data/station_modes.json"
STATION = "올림픽공원역 (5·9호선)"
CAR = "공원 주차장 (차량)"
GROUPS = ("미지정", "중장년", "그 밖")


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def reference_profile(history, weekday, group):
    # Each tour contributes one vote before weekday and audience-type weighting.
    repeats = Counter(r["투어ID"] for r in history)
    numerator = denominator = 0.0
    for r in history:
        w = (
            (3 if group == r["관객층"] else 1)
            * (2 if weekday == r["요일번호"] else 1)
            / repeats[r["투어ID"]]
        )
        numerator += w * r["두수단중역비중"]
        denominator += w
    return numerator / denominator if denominator else None


def earlier_other_tours(history, target):
    cutoff = (date.fromisoformat(target["날짜"]) - timedelta(days=2)).isoformat()
    return [
        r for r in history if r["날짜"] <= cutoff and r["투어ID"] != target["투어ID"]
    ]


def history_weight(history, prior):
    """Give more weight to the predictor with smaller earlier out-of-tour absolute errors."""
    losses = defaultdict(list)
    for r in history:
        earlier = earlier_other_tours(history, r)
        fitted = reference_profile(earlier, r["요일번호"], r["관객층"])
        if fitted is not None:
            observed = r["두수단중역비중"]
            losses[r["투어ID"]].append((abs(prior - observed), abs(fitted - observed)))
    # Equal tour weights so a long run does not determine the blend.
    fixed = sum(sum(x for x, _ in v) / len(v) for v in losses.values())
    learned = sum(sum(x for _, x in v) / len(v) for v in losses.values())
    return fixed / (fixed + learned) if fixed + learned else 0.5


def blend(prior, history_estimate, weight):
    return prior + weight * (history_estimate - prior)


def lookup(bundle, day, group):
    day = date.fromisoformat(day)
    valid = [p for p in bundle["periods"] if p["from"] <= day.isoformat()]
    if not valid:
        return None
    period = valid[-1]
    return dict(
        두수단중역비중=period["profiles"][group][day.weekday()],
        참고회차=period["count"],
        참고투어=period["tours"],
        마지막참고일=period["last"],
    )


def apply_profile(destinations, estimate):
    shares = {d["이름"]: d["비율"] for d in destinations}
    combined = shares[STATION] + shares[CAR]
    shares[STATION] = combined * estimate["두수단중역비중"]
    shares[CAR] = combined - shares[STATION]
    return [{**d, "비율": shares[d["이름"]]} for d in destinations]


def audit():
    import pandas as pd
    import numpy as np

    try:
        from . import subway_after_show as rail
    except ImportError:
        import subway_after_show as rail

    metro = rail.hourly(rows(rail.LINE9), rows(rail.LINE5))
    parking = pd.read_csv(
        DATA / "processed/parking/december_2025_holdout/차량_5분_2024_2025.csv.gz",
        index_col="시각_KST",
        parse_dates=True,
        usecols=["시각_KST", "출차", "입차기준일수록"],
    )
    quiet = sorted(
        date.fromisoformat(r["날짜"])
        for r in rows(rail.CLASSES)
        if r["구분"] == "비공연일"
    )
    sessions = defaultdict(set)
    for r in rows(DATA / "raw/kopis_v1/kspo_dome_sessions.csv"):
        if r["KOPIS_ID"]:
            sessions[r["날짜"]].add(r["KOPIS_ID"])
    outside = json.loads((ROOT / "web/data/outside.json").read_text())
    destinations = {d["id"]: d for d in outside["destinations"]}
    occupancy = destinations[CAR]["차량당_인원"]
    budget = (destinations[STATION]["비율"] + destinations[CAR]["비율"]) / sum(
        d["비율"] for d in destinations.values()
    )

    def window(day, minutes):
        ds = day.isoformat()
        after = (day + timedelta(days=1)).isoformat()
        five = metro.get((rail.STATION5, "승차", ds))
        nine = metro.get((rail.STATION9, "승차", ds))
        # hourly() uses 0 for a missing next day. Distinguish that from a recorded midnight zero.
        if not five or not nine or (rail.STATION9, "승차", after) not in metro:
            return None
        values = []
        for series in (five, nine):
            hours = range(minutes // 60, 25)
            if any(h not in series or not np.isfinite(series[h]) for h in hours):
                return None
            values.append(
                sum(series[h] * min(60, (h + 1) * 60 - minutes) / 60 for h in hours)
            )
        start = pd.Timestamp(day) + pd.Timedelta(minutes=minutes)
        idx = pd.date_range(
            start,
            pd.Timestamp(after) + pd.Timedelta(hours=1),
            freq="5min",
            inclusive="left",
        )
        bins = parking.reindex(idx)
        admission = parking.입차기준일수록
        if not all(
            admission.get(pd.Timestamp(day) + pd.Timedelta(days=offset), False)
            for offset in (-1, 0, 1)
        ):
            return None
        if bins.isna().any().any() or not bins.입차기준일수록.all():
            return None
        return np.array([*values, bins.출차.sum()], dtype=float)

    records = []
    for event in rows(rail.OUT / "after_show_days.csv"):
        if event["구분"] == "KSPO DOME 아님":
            continue
        ds = event["날짜"]
        day = date.fromisoformat(ds)
        row = dict(
            날짜=ds,
            공연=event["공연"],
            투어ID="|".join(sorted(sessions[ds])),
            요일번호=day.weekday(),
            관객층=event["관객층"],
            구분=event["구분"],
            기준시각=event["기준_시각"],
            판정="",
        )
        records.append(row)
        if event["기준_출처"] != rail.ONSET:
            row["판정"] = "퇴장 기준시각 미확인"
            continue
        hour, minute = map(int, event["기준_시각"].split(":"))
        start = hour * 60 + minute
        if not (18 * 60 <= start < 24 * 60 and start % 5 == 0):
            row["판정"] = "공통 관측시간 밖"
            continue
        measured = window(day, start)
        if measured is None:
            row["판정"] = "승차·출차 구간 미수록"
            continue
        candidates = [q for q in quiet if q + timedelta(days=1) < day]
        same = [q for q in candidates if q.weekday() == day.weekday()]
        for pool in [same, candidates]:
            refs = []
            controls = []
            for q in reversed(pool):
                obs = window(q, start)
                if obs is not None:
                    refs.append(q.isoformat())
                    controls.append(obs)
                if len(refs) == 8:
                    break
            if len(refs) >= 3:
                break
        if len(refs) < 3:
            row["판정"] = "이전 비공연 비교일 부족"
            continue
        s5, s9, cars = measured - np.mean(controls, axis=0)
        row.update(
            비교일="|".join(sorted(refs)),
            초과승차5_명=s5,
            초과승차9_명=s9,
            초과출차_대=cars,
        )
        if min(s5, s9, cars) < 0 or s5 + s9 + cars * occupancy <= 0:
            row["판정"] = "음수 또는 두 수단 수요 미확인"
            continue
        ratio = (s5 + s9) / (s5 + s9 + cars * occupancy)
        row.update(
            두수단중역비중=ratio,
            전체관객중역비중_추정=budget * ratio,
            전체관객중차량비중_추정=budget * (1 - ratio),
            판정=(
                "주변 공연 혼재"
                if event["구분"] != "단독"
                else "참고"
                if len(sessions[ds]) == 1
                else "공연 식별 불명"
            ),
        )
    df = pd.DataFrame(records)
    df.to_csv(OUTPUT, index=False, encoding="utf-8-sig")
    prior = destinations[STATION]["비율"] / (
        destinations[STATION]["비율"] + destinations[CAR]["비율"]
    )
    return [r for r in records if r["판정"] == "참고"], budget, prior


def main():
    history, budget, prior = audit()
    history.sort(key=lambda r: r["날짜"])
    if not history:
        raise ValueError("단독 공연 자료 없음")
    bundle = {"budget": budget, "periods": [], "shows": {}}
    for i, r in enumerate(history, 1):
        pool = history[:i]
        weight = history_weight(pool, prior)
        # The window closes at 01:00 next day. First knowable by midnight two days later.
        valid = date.fromisoformat(r["날짜"]) + timedelta(days=2)
        bundle["periods"].append(
            dict(
                **{"from": valid.isoformat()},
                last=r["날짜"],
                count=i,
                tours=len({x["투어ID"] for x in pool}),
                history_weight=weight,
                profiles={
                    g: [
                        round(blend(prior, reference_profile(pool, w, g), weight), 8)
                        for w in range(7)
                    ]
                    for g in GROUPS
                },
            )
        )
    known = json.loads((ROOT / "validation/shows.json").read_text())
    keywords = rows(DATA / "raw/kopis_v1/audience_groups.csv")
    for key, info in known.items():
        if isinstance(info, dict) and info.get("시작"):
            artist = key.partition("_")[2]
            bundle["shows"][key] = dict(
                artist=artist,
                day=info["시작"][:10],
                group="중장년"
                if any(r["키워드"] in artist for r in keywords)
                else "그 밖",
            )
    PROFILES.write_text(json.dumps(bundle, ensure_ascii=False, indent=1) + "\n")
    # Never score a tour against its own earlier nights.
    errors = []
    for r in history:
        past = earlier_other_tours(history, r)
        pred = reference_profile(past, r["요일번호"], r["관객층"])
        if pred is not None:
            weight = history_weight(past, prior)
            errors.append(
                dict(
                    날짜=r["날짜"],
                    투어ID=r["투어ID"],
                    참조회차=len(past),
                    자료비중=budget * r["두수단중역비중"],
                    예측비중=budget * blend(prior, pred, weight),
                    조합전_과거공연비중=budget * pred,
                    기존고정비중=budget * prior,
                    과거공연가중치=weight,
                )
            )
    import pandas as pd

    out = pd.DataFrame(errors)
    out.to_csv(
        OUTPUT.with_name("역비중_날짜순검증.csv"), index=False, encoding="utf-8-sig"
    )
    print(
        "참고", len(history), "투어", bundle["periods"][-1]["tours"], "검증", len(out)
    )
    print(
        "MAE %p 적용/과거공연단독/고정",
        (
            (out.예측비중 - out.자료비중).abs().mean() * 100,
            (out.조합전_과거공연비중 - out.자료비중).abs().mean() * 100,
            (out.기존고정비중 - out.자료비중).abs().mean() * 100,
        ),
    )


if __name__ == "__main__":
    main()
