"""Compare pre-show tail choices on unseen artists, with separate elapsed and clock scores."""

import argparse
from collections import defaultdict
from pathlib import Path
from statistics import mean

from . import archive_tail as archive, evaluate_archive_tail as previous
from . import (
    evaluate_unseen_tail as old,
    nearby_egress as nearby,
    unseen_artist as park,
)

DEFAULT_OUT = park.DATA / "선택보정_검증"
CONFIRMED = "회고_확인종료_경과"
PARTIAL = "회고_부분관측_경과"
PARTIAL_CLOCK = "회고_부분관측_예정시계"
FORWARD = "시간순_확인종료_예정시계"
PROXY = "시간순_예정종료관측_예정시계"
METHODS = ("기존", "항상보정", "선택보정")


def forecast(sessions, artist, tour, start, planned, dates, parking, cutoff):
    """No held-out end, crossings, or target population series enter this function."""
    if planned is None and dates.get(start.date()):
        raise ValueError("주변 공연과의 시차를 계산하려면 사전 예정 종료가 필요합니다.")
    # For a missing or explicitly empty nearby calendar, the target offsets are empty.
    # The forecast then has elapsed minutes only, independent of this placeholder.
    base, bounds, used = nearby.predict(
        sessions, artist, tour, start, planned or start, cutoff, dates, parking
    )
    donors = [s for s in sessions if s["show"] in used]
    labels = archive.archive_labels(artist, tour, cutoff)
    reference = nearby.eligible_reference(parking, artist, tour, cutoff)
    identities = [(s["artist"], s["tour"]) for s in donors]
    identities.extend((r["가수"], r["투어ID"]) for r in labels + reference)
    if any(
        park.artist_id(a) == park.artist_id(artist)
        or park.normal(t) == park.normal(tour)
        for a, t in identities
    ):
        raise ValueError("검증 가수 또는 투어가 학습에 포함됐습니다.")
    gate = archive.decision(base, labels)
    always, _ = archive.apply(
        base, bounds, labels, len({park.artist_id(s["artist"]) for s in donors})
    )
    info = {
        "학습자료마감_KST": cutoff or "회고",
        "예정종료_KST": planned,
        "확인종료_학습회차": "|".join(used),
        "보조후보_공연일": "|".join(sorted({r["공연일"] for r in labels})),
        "출차참고_공연일수": len(reference),
        **gate,
    }
    return info, dict(
        zip(METHODS, (base, always, always if gate["보정선택"] else base))
    )


def observations(sessions):
    shows = defaultdict(list)
    for protocol, s, _, _ in previous.protocols(sessions):
        if protocol not in (previous.PRIMARY, old.SCHEDULED):
            continue
        shows[(s["start"], s["artist"], s["tour"])].append(
            dict(
                kind="확인" if protocol == previous.PRIMARY else "예정기준",
                end=s["end"],
                curve=s["curve"],
                obs50=s["marks"][4],
                obs90=s["marks"][8],
                central=True,
            )
        )
    for s in previous.partial_observations():
        shows[(s["start"], s["artist"], s["tour"])].append(dict(kind="부분", **s))
    return shows


def scores(protocol, artist, tour, start, obs, forecast_info, marks, method, clock):
    offset = (
        (obs["end"] - forecast_info["예정종료_KST"]).total_seconds() / 60
        if clock
        else 0
    )
    err50 = marks[4] - obs["obs50"] - offset
    width = marks[8] - marks[4]
    actual_width = obs["obs90"] - obs["obs50"]
    err90 = marks[8] - obs["obs90"] - offset
    return {
        "검증": protocol,
        "공연일": start.date().isoformat(),
        "가수": artist,
        "투어ID": tour,
        "방법": method,
        "중앙시나리오": obs["central"],
        "관측기준_KST": obs["end"],
        **forecast_info,
        "선택안_보정실행": method == "선택보정" and forecast_info["보정선택"],
        "채점시점수": len(obs["curve"]),
        "관측50_분": obs["obs50"],
        "관측90_분": obs["obs90"],
        "예측50_분": marks[4],
        "예측90_분": marks[8],
        "관측후반폭_분": actual_width,
        "예측후반폭_분": width,
        "50_부호오차_분": err50,
        "후반폭_부호오차_분": width - actual_width,
        "90_부호오차_분": err90,
        **dict(
            zip(
                previous.METRICS,
                (
                    abs(err50),
                    abs(err90),
                    abs(width - actual_width),
                    park.curve_mae(marks, obs["curve"], offset),
                ),
            )
        ),
    }


def summarize(rows):
    groups = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    for r in rows:
        if r["중앙시나리오"]:
            groups[r["검증"]][r["방법"]][r["가수"]].append(r)
    result = []
    for protocol, methods in groups.items():
        selected = methods["선택보정"]
        for metric in previous.METRICS:
            averages = {
                method: mean(
                    mean(r[metric] for r in shows) for shows in artists.values()
                )
                for method, artists in methods.items()
            }
            result.append(
                {
                    "검증": protocol,
                    "가수수": len(selected),
                    "회차수": sum(map(len, selected.values())),
                    "보정선택회차수": sum(
                        r["보정선택"] for shows in selected.values() for r in shows
                    ),
                    "지표": metric,
                    **averages,
                    "기존대비_감소": averages["기존"] - averages["선택보정"],
                    "항상보정대비_감소": averages["항상보정"] - averages["선택보정"],
                }
            )
    return result


def run(out=DEFAULT_OUT):
    sessions = park.load_sessions(park.HISTORY)
    dates, parking = nearby.calendar(), park.records(nearby.REFERENCE)
    schedule = {
        r["날짜"]: r
        for r in park.records(park.ROOT / "data/raw/kopis_v1/kspo_dome_sessions.csv")
    }
    rows, coverage = [], []
    for (start, artist, tour), scenarios in sorted(observations(sessions).items()):
        day = start.date().isoformat()
        entry = schedule[day]
        if entry["KOPIS_ID"] != tour or entry["마지막_시작"] != start.strftime("%H:%M"):
            raise ValueError(f"공식 일정과 검증 회차 불일치 {day}")
        planned = (
            park.kst(day + " " + entry["예정_종료"]) if entry["예정_종료"] else None
        )
        kind = scenarios[0]["kind"]
        earlier = any(
            s["available"] <= start
            and park.artist_id(s["artist"]) != park.artist_id(artist)
            and park.normal(s["tour"]) != park.normal(tour)
            for s in sessions
        )
        coverage.append(
            {
                "공연일": day,
                "가수": artist,
                "투어ID": tour,
                "관측기준": kind,
                "예정종료_KST": planned,
                "공연전_타가수_학습가능": earlier,
                "시간순_시계검증": bool(earlier and planned),
            }
        )
        protocols = []
        if kind in ("확인", "부분"):
            protocols.append((CONFIRMED if kind == "확인" else PARTIAL, None, False))
            if kind == "부분" and planned:
                protocols.append((PARTIAL_CLOCK, None, True))
        if earlier and planned:
            protocols.append(
                (
                    {
                        "확인": FORWARD,
                        "예정기준": PROXY,
                        "부분": "시간순_부분관측_예정시계",
                    }[kind],
                    start,
                    True,
                )
            )
        for protocol, cutoff, clock in protocols:
            info, predictions = forecast(
                sessions, artist, tour, start, planned, dates, parking, cutoff
            )
            for obs in scenarios:
                rows.extend(
                    scores(
                        protocol, artist, tour, start, obs, info, marks, method, clock
                    )
                    for method, marks in predictions.items()
                )
    out.mkdir(parents=True, exist_ok=True)
    park.write_rows(out / "회차별_오차와_선택근거.csv", rows)
    park.write_rows(out / "가수동일가중_요약.csv", summarize(rows))
    park.write_rows(out / "시간순검증_가능여부.csv", coverage)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    run(parser.parse_args().out)
