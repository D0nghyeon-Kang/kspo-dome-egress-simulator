"""Compare sold-zone and baseline forecasts after the scheduled end of standing shows."""

import argparse
from datetime import date, timedelta
from math import ceil, floor
from pathlib import Path
from statistics import mean

import numpy as np

from . import evaluate_unseen_hourly as hourly
from . import ticket_layouts as seats
from . import unseen_artist as u
from .evaluate_ticket_layouts import training_pool

HOURS = np.arange(17, 28)  # 17:00 to 03:00 the next morning
OFFICIAL = "현장예매"
BROADCAST = "생중계편성만"
NET = "3시간순감소_절대오차_명"
CHANGE = "온전한시간당증감_MAE_명"
PEAK = "피크시간대_절대오차_시간"
ARTIST_NAMES = {
    "day6": ("day6", "데이식스"),
    "shinee태민": ("shinee", "샤이니", "taemin", "태민"),
    "riize": ("riize", "라이즈"),
    "boynextdoor": ("boynextdoor", "보이넥스트도어"),
}


def artist_calendar(notices, artist):
    aliases = ARTIST_NAMES[artist]
    return {
        date.fromisoformat(r["날짜"])
        for r in notices
        if any(name in "".join(r["공연명"].casefold().split()) for name in aliases)
    }


def night_indices(dates, hours):
    indices = {(d, h): i for i, (d, h) in enumerate(zip(dates, hours))}
    if len(indices) != len(dates):
        raise ValueError("날짜·시각이 중복된 인구 관측")
    result = {}
    for d in set(dates):
        keys = [(d + timedelta(days=int(h // 24)), int(h % 24)) for h in HOURS]
        if all(k in indices for k in keys):
            result[d] = [indices[k] for k in keys]
    return result


def peak_hours(changes, starts):
    if np.min(changes) >= 0:
        return []
    return [int(h) for h, delta in zip(starts, changes) if delta == min(changes)]


def interval_label(hour):
    return f"{hour % 24:02d}–{(hour + 1) % 24:02d}시"


def window_scores(obs, pred, end):
    if end < HOURS[0] or end + 3 > HOURS[-1]:
        raise ValueError("3시간 전체를 포함하는 시간별 인구가 필요합니다")
    if not all(len(v) == len(HOURS) and np.isfinite(v).all() for v in (obs, pred)):
        raise ValueError("예측 또는 관측 인구 누락")

    def net(values):
        first, last = np.interp([end, end + 3], HOURS, values)
        return float(first - last)

    # Interpolate only the endpoints for the net. For the peak compare complete
    # observed one-hour intervals, avoiding attribution of any pre-end decline.
    starts = np.arange(ceil(end), floor(end + 3))
    observed = np.diff(obs)[starts - HOURS[0]]
    predicted = np.diff(pred)[starts - HOURS[0]]
    a, b = peak_hours(observed, starts), peak_hours(predicted, starts)
    return {
        "관측_3시간순감소_명": net(obs),
        "예측_3시간순감소_명": net(pred),
        NET: abs(net(obs) - net(pred)),
        CHANGE: float(np.mean(abs(predicted - observed))),
        "관측_감소피크": "|".join(map(interval_label, a)),
        "예측_감소피크": "|".join(map(interval_label, b)),
        PEAK: min(abs(i - j) for i in a for j in b) if a and b else None,
    }


def anchors(ticket, start):
    onsite = ticket["현장공지_러닝타임_분"]
    proxy = ticket["생중계편성_분"]
    if onsite:
        yield OFFICIAL, start + int(onsite) / 60
    elif proxy:
        yield BROADCAST, start + int(proxy) / 60
    # For a full-cohort sensitivity check, vary only the missing venue durations.
    for minutes in (150, 180, 210):
        yield f"15회_미확인{minutes}분가정", start + int(onsite or minutes) / 60


def replay(folder, history=None, extra_calendar=None):
    rows, dates, hours, evening, artists, scheduled, y = hourly.inputs(folder, history)
    nights = night_indices(dates, hours)
    keys = {d: rows[ix[0]]["KSPO_ID"] for d, ix in evening.items()}
    labels = {d: u.artist_id(a) if a else None for d, a in artists.items()}
    layouts = seats.read_catalog()
    archived = seats.by_day(layouts)
    catalog = seats.standing_schedule()
    notices = u.records(folder / "공원_공연일정.csv")
    if history:
        path = extra_calendar or history.with_name(
            f"{min(dates).year}_공원_공연일정.csv"
        )
        notices += u.records(path)
    population = {
        d
        for d in scheduled
        if date(2025, 4, 1) <= d < date(2026, 1, 1)
        and d in archived
        and archived[d].mode == "스탠딩"
    }
    if population != set(catalog):
        raise ValueError(f"검증 회차와 예매 일정 불일치 {population ^ set(catalog)}")
    details = []
    for day, ticket in sorted(catalog.items()):
        ix = nights[day]
        context = rows[ix[0]]
        layout = seats.available(layouts, ticket["행사ID"], day)
        if (
            layout is None
            or keys[day] != ticket["행사ID"]
            or context["KSPO_사전시작시각"] != ticket["예매시작_KST"]
        ):
            raise ValueError(f"예매 일정·공원 일정·배치 불일치 {day}")
        starts = hourly.parse_starts(ticket["예매시작_KST"])
        quarter = date(day.year, 1 + 3 * ((day.month - 1) // 3), 1)
        cutoff = quarter - timedelta(days=30)
        pool = training_pool(set(dates), cutoff, labels, keys, day)
        # Exclude the held-out artist even when listed at a different park venue,
        # plus spillover. Check the calendar date of after-midnight data too.
        held = artist_calendar(notices, labels[day]) | {
            d for d in dates if keys[d] == keys[day] or labels.get(d) == labels[day]
        }
        held |= {d + timedelta(days=1) for d in held}
        pool = {
            d
            for d in pool
            if d in nights
            and d + timedelta(days=1) < cutoff
            and d not in held
            and d + timedelta(days=1) not in held
            and np.isfinite(y[nights[d]]).all()
        }
        donors = sorted(
            d for d in pool if labels.get(d) and rows[nights[d][0]]["KSPO_사전시작시각"]
        )
        groups = sorted({labels[d] for d in donors})
        distances = seats.compare_days(archived, layout, donors, "zones")
        for method, weights in (("기존", {}), ("판매구역", distances)):
            pred = hourly.comparable_concerts(
                pool,
                day,
                starts,
                int(context["주변행사수_전날공지"]),
                labels,
                nights,
                rows,
                y,
                layout_distances=weights,
            )
            for kind, end in anchors(ticket, starts[0]):
                details.append(
                    {
                        "공연일": day,
                        "가수": ticket["가수"],
                        "행사ID": ticket["행사ID"],
                        "종료근거": kind,
                        "기준종료_KST": f"{int(end):02d}:{round(end * 60) % 60:02d}",
                        "방법": method,
                        "학습관측마지막일": max(pool) + timedelta(days=1),
                        "학습공연일": "|".join(map(str, donors)),
                        "학습가수": "|".join(groups),
                        "배치확인학습일수": len(distances),
                        **window_scores(y[ix], pred, end),
                    }
                )
    return details


def summary(rows):
    output = []
    for kind in dict.fromkeys(r["종료근거"] for r in rows):
        selected = [r for r in rows if r["종료근거"] == kind]
        base = {r["공연일"]: r for r in selected if r["방법"] == "기존"}
        candidate = [r for r in selected if r["방법"] == "판매구역"]
        for metric in (NET, CHANGE, PEAK):
            paired = [
                (base[r["공연일"]], r)
                for r in candidate
                if base[r["공연일"]][metric] is not None and r[metric] is not None
            ]
            artists = sorted({c["가수"] for _, c in paired})

            def macro(index):
                if artists:
                    return mean(
                        mean(p[index][metric] for p in paired if p[index]["가수"] == a)
                        for a in artists
                    )

            b, c = macro(0), macro(1)
            output.append(
                {
                    "종료근거": kind,
                    "지표": metric,
                    "대상회차": len(base),
                    "공통채점회차": len(paired),
                    "채점가수": len(artists),
                    "기존오차": b,
                    "판매구역오차": c,
                    "오차감소": b - c if paired else None,
                    "개선회차": sum(x[metric] > y[metric] + 1e-9 for x, y in paired),
                    "동일회차": sum(
                        abs(x[metric] - y[metric]) <= 1e-9 for x, y in paired
                    ),
                    "악화회차": sum(x[metric] + 1e-9 < y[metric] for x, y in paired),
                }
            )
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--extra-history", type=Path)
    parser.add_argument(
        "--extra-calendar", type=Path, help="추가 연도 공원 전체 공연 일정"
    )
    parser.add_argument(
        "--out", type=Path, default=u.ROOT / "data/processed/venue/예매좌석도"
    )
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    details, summaries = [], []
    histories = [("2025", None)]
    if args.extra_history:
        histories.append(("2024+2025", args.extra_history))
    for label, history in histories:
        result = replay(args.data_dir, history, args.extra_calendar)
        details.extend(dict(학습연도=label, **r) for r in result)
        summaries.extend(dict(학습연도=label, **r) for r in summary(result))
    u.write_rows(args.out / "스탠딩_종료후_회차비교.csv", details)
    u.write_rows(args.out / "스탠딩_종료후_가수동일가중.csv", summaries)


if __name__ == "__main__":
    main()
