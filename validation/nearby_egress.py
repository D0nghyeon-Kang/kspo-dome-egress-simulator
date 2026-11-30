"""Transfer the post-median duration between park schedules without using target observations."""

from collections import defaultdict
from datetime import date, datetime, timedelta
from statistics import median
from math import isfinite

if __package__:
    from . import unseen_artist as u, ticket_layouts
else:
    import unseen_artist as u
    import ticket_layouts

CALENDAR = u.DATA / "주변공연_저녁일정.csv"
# Published venue capacities, not attendance. Assume equal occupancy as a scenario.
SEATS = {"올림픽홀": 2452, "우리금융아트홀": 1184, "핸드볼경기장": 5003}
DOME_SEATS = 15000


def calendar(path=CALENDAR, assumed_duration_delta=0):
    days = defaultdict(list)
    empty = set()
    seen = set()
    for row in u.records(path):
        day = date.fromisoformat(row["공연일"])
        venue = row["장소"]
        if venue == "없음":
            if day in days:
                raise ValueError(f"주변 일정 중복 {day}")
            days[day] = []
            empty.add(day)
            continue
        start = u.kst(f"{day} {row['시작_KST']}")
        if (venue, start) in seen or day in empty or venue not in SEATS:
            raise ValueError(f"주변 일정 또는 장소 확인 필요 {venue} {start}")
        seen.add((venue, start))
        duration = int(row["소요_분"])
        if row["시간근거"] == "소요시간 가정":
            duration += assumed_duration_delta
        if duration <= 0:
            raise ValueError("주변 공연 시간은 양수여야 합니다.")
        days[day].append(
            (start + timedelta(minutes=duration), SEATS[venue] / DOME_SEATS)
        )
    return dict(days)


def offsets(events, anchor):
    return [((end - anchor).total_seconds() / 60, weight) for end, weight in events]


def mixture(marks, waves):
    """Crossings of the weighted venue CDFs using the same 60–90 minute floor as the observation."""
    active = [(delay, weight) for delay, weight in waves if -marks[-1] < delay < 75]
    if not active:
        return list(marks)

    def cumulative(t):
        return u.fraction(marks, t) if t > 0 else 0.0

    def combined(t):
        return cumulative(t) + sum(
            weight * cumulative(t - delay) for delay, weight in active
        )

    # Use all changes of slope so no thresholds are snapped to 5-minute bins.
    knots = {0, 75, 90, *marks}
    for delay, _ in active:
        knots.update(delay + t for t in [0, *marks])
    initial, floor = combined(0), combined(75)
    if floor <= initial:
        return list(marks)
    curve = [
        (t, (combined(t) - initial) / (floor - initial))
        for t in sorted(knots)
        if 0 <= t <= 90
    ]
    return [u.cp.time_to(curve, q / 100) for q in u.LEVELS]


def transfer(session, marks, target_events, anchor, dates):
    source_events = dates.get(session["start"].date())
    if source_events is None or target_events is None:
        return marks
    home = mixture(marks, offsets(source_events, session["end"]))
    away = mixture(marks, offsets(target_events, anchor))
    # Model timing differences after 50%. Early thresholds come from the pedestrian record.
    adjusted = list(marks[:5])
    for q in range(5, len(marks)):
        duration_shift = (away[q] - away[4]) - (home[q] - home[4])
        value = max(adjusted[-1], min(90.0, marks[q] + duration_shift))
        if not isfinite(value):
            raise ValueError("예측 경과시간 오류")
        adjusted.append(value)
    return adjusted


REFERENCE = u.DATA / "2025_단독공연_출차후반.csv"
# The underlying dated parking surge table was already on disk at this time (KST).
REFERENCE_AVAILABLE = datetime(2026, 11, 25, 22, 35)


def eligible_reference(rows, artist, tour, cutoff):
    if cutoff is not None and cutoff < REFERENCE_AVAILABLE:
        return []
    return [
        r
        for r in rows
        if u.artist_id(r["가수"]) != u.artist_id(artist)
        and u.normal(r["투어ID"]) != u.normal(tour)
        and (cutoff is None or date.fromisoformat(r["공연일"]) < cutoff.date())
    ]


def reference_duration(rows):
    groups = defaultdict(list)
    for r in rows:
        width = float(r["출차급증90_분"]) - float(r["출차급증50_분"])
        if width <= 0 or not isfinite(width):
            raise ValueError("출차 참고 구간 오류")
        groups[u.artist_id(r["가수"])].append(width)
    return median(median(g) for g in groups.values()) if groups else None


def pool_tail(marks, prior, count):
    width = marks[8] - marks[4]
    if prior is None or width <= 0:
        return list(marks)
    # Treat the entire non-pedestrian archive as one reference, independent of its size.
    factor = (count + prior / width) / (count + 1)
    return list(marks[:5]) + [
        min(90, marks[4] + (m - marks[4]) * factor) for m in marks[5:]
    ]


def predict(sessions, artist, tour, start, anchor, cutoff, dates, reference,
            *, layouts=None, target_layout=None):
    _, _, used = u.fit(sessions, artist, tour, cutoff)
    if layouts and target_layout:
        eligible = [s for s in sessions if s["show"] in used]
        sessions = ticket_layouts.select_park_donors(eligible, layouts, target_layout)
        used = [s["show"] for s in sessions]
    count = len({u.artist_id(s["artist"]) for s in sessions if s["show"] in used})
    prior = reference_duration(eligible_reference(reference, artist, tour, cutoff))
    target_events = dates.get(start.date())

    def adjusted(s):
        marks = pool_tail(s["marks"], prior, count)
        return transfer(s, marks, target_events, anchor, dates)

    return u.fit(sessions, artist, tour, cutoff, transform=adjusted)
