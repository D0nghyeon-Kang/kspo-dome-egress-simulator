"""Estimate post-median park decline duration from incomplete, independently archived shows."""

from bisect import bisect_left
from collections import defaultdict
from datetime import datetime, timedelta
from statistics import median

if __package__:
    from . import nearby_egress as nearby, unseen_artist as park
else:
    import nearby_egress as nearby
    import unseen_artist as park

ARCHIVE = park.ROOT / "data/raw/population_archive"
# All source files were verified at revisions preceding this cutoff; reports were already public.
SOURCE_CUTOFF = datetime(2026, 11, 20, 9)
FIVE = timedelta(minutes=5)


def grid_crossings(points, anchor):
    """Interpolate only an isolated missing slot for this training estimate, never for scoring."""
    times = sorted(points)
    grid = []
    observed = 0
    for step in range(-1, 20):
        when = anchor + step * FIVE
        if when in points:
            lo, hi = points[when]
            observed += 1
        else:
            i = bisect_left(times, when)
            if i == 0 or i == len(times) or times[i] - times[i - 1] != 2 * FIVE:
                raise ValueError(f"후반 폭 계산에 필요한 인접 5분 관측 누락 {when}")
            lo, hi = [
                (a + b) / 2 for a, b in zip(points[times[i - 1]], points[times[i]])
            ]
        grid.append((when, lo, hi, (lo + hi) / 2))
    marks, _ = park.observed_profile(grid, anchor)
    width = marks[8] - marks[4]
    if width <= 0:
        raise ValueError(f"50%→90% 경과시간 확인 불가 {anchor}")
    return marks[4], width, observed


def grid_width(points, anchor):
    _, width, observed = grid_crossings(points, anchor)
    return width, observed


def archive_labels(artist="", tour="", cutoff=None, *, include_half=False):
    if cutoff is not None and cutoff < SOURCE_CUTOFF:
        return []
    calendar = {
        r["날짜"]: r
        for r in park.records(park.ROOT / "data/raw/kopis_v1/kspo_dome_sessions.csv")
    }
    evidence = []
    for row in park.records(ARCHIVE / "현장시간근거.csv"):
        if not row["현장소요_하한참고_분"]:
            continue
        if park.artist_id(row["가수"]) == park.artist_id(artist) or park.normal(
            row["투어ID"]
        ) == park.normal(tour):
            continue
        day = row["공연일"]
        event = calendar[day]
        if (
            event["KOPIS_ID"] != row["투어ID"]
            or event["마지막_시작"] != row["공식시작_KST"]
        ):
            raise ValueError(f"공연일정 불일치 {day}")
        evidence.append(row)
    wanted = {r["공연일"] for r in evidence}
    points = defaultdict(dict)
    for r in park.records(ARCHIVE / "공연일_공원인구.csv"):
        if r["공연일"] not in wanted:
            continue
        t = park.kst(r["기준시각_KST"])
        lo, hi = int(r["최소인구"]), int(r["최대인구"])
        day = t.date().isoformat()
        if (
            day != r["공연일"]
            or t in points[day]
            or t.minute % 5
            or t.second
            or not 0 <= lo <= hi
            or r["장소코드"] != "POI127"
        ):
            raise ValueError(f"기준시각 또는 인구 범위 오류 {t}")
        points[day][t] = (lo, hi)
    labels = []
    for row in evidence:
        day = row["공연일"]
        start = park.kst(f"{day} {row['공식시작_KST']}")
        low, high = int(row["현장소요_하한참고_분"]), int(row["현장소요_상한참고_분"])
        # ±10 min is a sensitivity assumption for a rounded report and a scheduled start.
        for duration in range(low - 10, high + 11, 5):
            anchor = start + timedelta(minutes=duration)
            half, width, n = grid_crossings(points[day], anchor)
            labels.append(
                dict(
                    공연일=day,
                    가수=row["가수"],
                    투어ID=row["투어ID"],
                    가정종료_KST=anchor,
                    실제관측칸=n,
                    기대칸=21,
                    후반폭_분=width,
                    **({"공식시작_KST": start, "절반도달_분": half} if include_half else {}),
                )
            )
    return labels


def reference_width(labels, scenario="median"):
    """One vote per performance and then per artist; endpoints vary independently across shows."""
    reduce = {"median": median, "low": min, "high": max}[scenario]
    by_show = defaultdict(list)
    for r in labels:
        by_show[(park.artist_id(r["가수"]), r["공연일"])].append(r["후반폭_분"])
    by_artist = defaultdict(list)
    for (artist, _), widths in by_show.items():
        by_artist[artist].append(reduce(widths))
    return (
        median(median(values) for values in by_artist.values()) if by_artist else None
    )


def decision(marks, labels):
    """Compare two pre-show duration estimates at the resolution of the observations."""
    width = marks[8] - marks[4]
    prior = reference_width(labels)
    threshold = FIVE.total_seconds() / 60
    gap = width - prior if prior is not None else None
    if prior is None:
        reason = "사용 가능한 다른 가수의 보조 자료 없음"
    elif width <= 0:
        reason = "기존 50→90% 예측 폭이 0 이하"
    elif abs(gap) < threshold:
        reason = "예측 폭 차이가 관측 한 칸 미만"
    else:
        reason = "예측 폭 차이가 관측 한 칸 이상"
    return {
        "기존후반폭_분": width,
        "보조후반폭_분": prior,
        "기존빼기보조_분": gap,
        "판정기준_분": threshold,
        "보정선택": prior is not None and width > 0 and abs(gap) >= threshold,
        "선택근거": reason,
    }


def apply(marks, bounds, labels, full_artist_count, scenario="median"):
    prior = reference_width(labels, scenario)
    if prior is None:
        return marks, bounds
    revised = nearby.pool_tail(marks, prior, full_artist_count)
    # Keep donor envelopes on the same transformed scale as their pooled prediction.
    old_width = marks[8] - marks[4]
    if old_width <= 0:
        return marks, bounds
    factor = (full_artist_count + prior / old_width) / (full_artist_count + 1)
    new_bounds = list(bounds[:5])
    for q in range(5, len(marks)):
        # For stretching, the smallest possible adjusted time uses the latest median.
        bases = bounds[4] if factor <= 1 else tuple(reversed(bounds[4]))
        interval = tuple(
            max(previous, min(90.0, base + (value - base) * factor))
            for previous, base, value in zip(new_bounds[-1], bases, bounds[q])
        )
        new_bounds.append(interval)
    return revised, new_bounds
