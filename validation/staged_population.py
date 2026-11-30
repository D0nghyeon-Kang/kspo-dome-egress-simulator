"""Pre-show forecasts of the show end, elapsed time to 50%, and remaining park decline."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import median

from . import archive_tail as archive, nearby_egress as nearby
from . import two_stage_parking_peak as clocks, unseen_artist as park

BASE = "기존"
SELECT = "기존+후반선택"
END = "종료예측만"
HALF = "종료+50%예측"
COMBINED = "종료+50%예측+후반선택"
ADAPTIVE = "공연전 종료보정량 선택"
# One minute late at the halfway point costs twice as much as one minute early.
LATE_COST = 2
SCHEDULE = park.ROOT / "data/raw/kopis_v1/kspo_dome_sessions.csv"


def end_history():
    _, _, history = clocks.load_data()
    early = {
        r["공연일"]: r["KOPIS_ID"]
        for r in park.records(
            clocks.paired.ROOT / "2022_2023_차량추가/공연일정_학습판정.csv"
        )
    }
    history["KOPIS_ID"] = [early.get(day, "") for day in history.index]
    return history


def notice(start, tour):
    matches = [
        r
        for r in park.records(SCHEDULE)
        if r["날짜"] == start.date().isoformat()
        and r["마지막_시작"] == start.strftime("%H:%M")
        and park.normal(r["KOPIS_ID"]) == park.normal(tour)
    ]
    if len(matches) > 1:
        raise ValueError("동일 시각의 공지 회차 중복")
    if not matches:
        return "", None
    row = matches[0]
    end = park.kst(row["날짜"] + " " + row["예정_종료"]) if row["예정_종료"] else None
    if end is not None and end < start:
        end += timedelta(days=1)
    return row["공연명"], end


def end_forecast(history, artist, tour, start, planned, title, as_of):
    last_day = min(as_of, start).date().isoformat()
    keep = (
        (history.index < last_day)
        & history.종료가용일.lt(last_day)
        & history.가수ID.map(park.artist_id).ne(park.artist_id(artist))
    )
    for col in ("투어ID", "행사별칭", "KOPIS_ID"):
        keep &= history[col].map(park.normal).ne(park.normal(tour))
    refs = history.loc[keep]
    if planned is None:
        if refs.empty:
            raise ValueError(
                "공지 종료와 사용 가능한 타가수 종료 기록이 모두 없습니다."
            )
        # One vote per artist for both the nominal baseline and the actual runtime.
        nominal = refs.groupby("가수ID").러닝타임.median().median()
        actual = (refs.러닝타임 + refs.지연_분).groupby(refs.가수ID).median().median()
        anchor = start + timedelta(minutes=float(nominal))
        predicted = start + timedelta(minutes=float(actual))
    else:
        if planned <= start:
            raise ValueError("예정 종료는 시작 이후여야 합니다.")
        anchor = planned
        duration = (planned - start).total_seconds() / 60
        delay = clocks.end_delay(refs, duration, clocks.kind(title) if title else None)
        predicted = planned + timedelta(minutes=delay)
    return anchor, predicted, list(refs.index)


def half_samples(donors, labels, start):
    """Elapsed T50 samples and start-time weights, with one vote for the weak archive."""
    weak = defaultdict(list)
    for r in labels:
        weak[(park.artist_id(r["가수"]), r["공식시작_KST"])].append(r["절반도달_분"])
    full_counts = Counter(park.artist_id(s["artist"]) for s in donors)
    weak_counts = Counter(artist for artist, _ in weak)
    inputs = [
        (s["start"], s["marks"][4], 1 / full_counts[park.artist_id(s["artist"])])
        for s in donors
    ]
    inputs.extend(
        (when, median(times), 1 / (len(weak_counts) * weak_counts[artist]))
        for (artist, when), times in weak.items()
    )
    if not inputs:
        raise ValueError("50% 도달시간을 학습할 타가수 관측이 없습니다.")
    samples = []
    for when, elapsed, weight in inputs:
        gap = abs((when.hour - start.hour) * 60 + when.minute - start.minute)
        weight *= 2 ** (-min(gap, 1440 - gap) / 90)
        samples.append((elapsed, weight))
    return samples


def weighted_half(samples):
    weighted, total = 0.0, 0.0
    for elapsed, weight in samples:
        weighted += elapsed * weight
        total += weight
    return weighted / total


def half_minutes(donors, labels, start):
    return weighted_half(half_samples(donors, labels, start))


def select_delay(refs, start, planned, previous_end, title, half, samples):
    """Minimize pre-show asymmetric T50 loss on the 5-minute grid toward the published end."""
    if planned is None:
        return previous_end, {
            "선택보정_분": None,
            "종전보정_분": None,
            "후보별50비용": [],
            "종료추정근거": "예정 종료 미공고, 타가수 실소요시간 중앙값",
        }
    previous = round((previous_end - planned).total_seconds() / 60)
    duration = (planned - start).total_seconds() / 60
    choices = []
    if not refs.empty:
        weights = clocks.end_weights(
            refs, duration, clocks.kind(title) if title else None
        )
        total = sum(w for _, w in samples)
        # Different archives measure the two stages. These are weighted scenarios,
        # not concerts with paired observations of both quantities.
        scenarios = [
            (delay + elapsed, float(weights.loc[day]) * w / total)
            for day, delay in refs.지연_분.items()
            for elapsed, w in samples
        ]
        for shift in range(min(0, previous), max(0, previous) + 1, 5):
            if duration + shift <= 0:
                continue
            cost = 0.0
            for observed, weight in scenarios:
                error = shift + half - observed
                cost += weight * max(LATE_COST * error, -error)
            choices.append({"보정_분": shift, "가중비용_분": cost})
    # Round only for comparing numerical ties. Prefer the published clock in a tie.
    best = 0
    if choices:
        winner = min(
            choices, key=lambda r: (round(r["가중비용_분"], 10), abs(r["보정_분"]))
        )
        best = winner["보정_분"]
    return planned + timedelta(minutes=best), {
        "선택보정_분": best,
        "종전보정_분": previous,
        "후보별50비용": choices,
        "50지연비용배수": LATE_COST,
        "종료추정근거": "과거 가수의 종료 지연과 50% 도달 소요로 비용 최소화"
        if choices
        else "공식 예정, 타가수 종료 이력 없음",
    }


def set_half(marks, half):
    """Rescale early knots, then translate later knots to preserve their duration from T50."""
    old = marks[4]
    if old <= 0 or half <= 0:
        raise ValueError("50% 도달시간이 양수여야 합니다.")
    return (
        [m * half / old for m in marks[:4]]
        + [half]
        + [half + (m - old) for m in marks[5:]]
    )


@dataclass
class Forecast:
    end: datetime
    marks: list
    applied: bool = False


def forecast(
    sessions,
    history,
    artist,
    tour,
    start,
    planned,
    title,
    cutoff,
    dates,
    parking,
    *,
    choose_delay=False,
):
    """cutoff=None allows later unrelated park donors only in retrospective validation."""
    if choose_delay and (cutoff is None or cutoff >= start):
        raise ValueError(
            "종료보정량 선택에는 공연 시작 전의 자료 마감시각이 필요합니다."
        )
    anchor, end, clock_days = end_forecast(
        history, artist, tour, start, planned, title, cutoff or start
    )
    labels = archive.archive_labels(artist, tour, cutoff, include_half=True)

    def shape(at):
        marks, bounds, used = nearby.predict(
            sessions, artist, tour, start, at, cutoff, dates, parking
        )
        donors = [s for s in sessions if s["show"] in used]
        decision = archive.decision(marks, labels)
        adjusted = marks
        if decision["보정선택"]:
            n = len({park.artist_id(s["artist"]) for s in donors})
            adjusted, _ = archive.apply(marks, bounds, labels, n)
        return marks, adjusted, decision, donors

    base, old_tail, old_gate, _ = shape(anchor)
    at_end, new_tail, gate, donors = shape(end)
    samples = half_samples(donors, labels, start)
    half = weighted_half(samples)
    predictions = {
        BASE: Forecast(anchor, base),
        SELECT: Forecast(anchor, old_tail, old_gate["보정선택"]),
        END: Forecast(end, at_end),
        HALF: Forecast(end, set_half(at_end, half)),
        COMBINED: Forecast(end, set_half(new_tail, half), gate["보정선택"]),
    }
    details = {
        "공연명": title,
        "공지종료_KST": planned.isoformat() if planned else None,
        "기준종료_KST": anchor.isoformat(),
        "예측종료_KST": end.isoformat(),
        "종료추정근거": (
            "공식 예정+유사 공연 지연"
            if clock_days
            else "공식 예정, 타가수 종료 이력 없음"
        )
        if planned
        else "타가수 실소요시간 중앙값",
        "종료학습_공연일": clock_days,
        "확인인구_학습회차": [s["show"] for s in donors],
        "부분인구_학습일": sorted({r["공연일"] for r in labels}),
        "종료후50_분": half,
        **gate,
    }
    if choose_delay:
        selected_end, selection = select_delay(
            history.loc[clock_days], start, planned, end, title, half, samples
        )
        _, selected_tail, selected_gate, _ = shape(selected_end)
        predictions[ADAPTIVE] = Forecast(
            selected_end, set_half(selected_tail, half), selected_gate["보정선택"]
        )
        details.update(
            selection, **selected_gate, 예측종료_KST=selected_end.isoformat()
        )
    return predictions, details
