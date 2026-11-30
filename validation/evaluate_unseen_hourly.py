"""Replay pre-announced Olympic Park schedules against hourly Oryun-dong population."""

import argparse
import importlib.util
import re
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from statistics import mean

import numpy as np

if __package__:
    from . import ticket_layouts
    from .unseen_artist import artist_id, records, write_rows
else:
    import ticket_layouts
    from unseen_artist import artist_id, records, write_rows

# Stable artist IDs across fan concerts, encores and new tours. Group SHINee with TAEMIN.
ARTISTS = {
    "4910": None,
    "4911": "나훈아",
    "4912": "다비치",
    "4915": "BABYMONSTER",
    "4922": "THE BOYZ",
    "4920": "황영웅",
    "4923": "윤하",
    "4921": "영탁",
    "4924": "j-hope",
    "4925": "태연",
    "4926": "aespa",
    "4942": "ATEEZ",
    "4943": "IVE",
    "4944": "2NE1",
    "4952": "ZEROBASEONE",
    "4956": "SHINee·태민",
    "4953": "YUURI",
    "4966": "DAY6",
    "4958": "SHINee·태민",
    "4959": None,
    "4969": "백현",
    "4970": None,
    "4980": "RIIZE",
    "4982": "HIGHLIGHT",
    "4984": "MONSTA X",
    "4981": "BOYNEXTDOOR",
    "4989": "잔나비",
    "4992": "THE BOYZ",
    "4995": "PLAVE",
    "4997": "SUPER JUNIOR",
    "4998": "aespa",
    "5005": "크리스토퍼",
    "5001": "아이유",
    "5008": "ZEROBASEONE",
    "5011": "TREASURE",
    "5017": "ENHYPEN",
    "5018": "IVE",
    "5019": "김동률",
    "5020": "임영웅",
    "5030": "god",
    "5032": "이문세",
    "5047": "DAY6",
    "5042": "성시경",
}
MODELS = (
    "같은요일평균",
    "공연시작과주변일정",
    "공지소요시간추가",
    "다른가수_유사공연",
    "최근8회_같은요일평균",
)
METRICS = ("저녁인구_MAE_명", "시간당증감_MAE_명", "최대순감소시간_오차_시간")


def planned_ends(notices):
    ends = defaultdict(list)
    tickets = ticket_layouts.standing_schedule()
    for r in notices:
        if "KSPO DOME" not in r["장소"] or r["전날까지등록"] != "1":
            continue
        duration = re.fullmatch(
            r"\s*(?:총\s*)?(\d+)\s*분(?:\s*예정)?(?:\s*\([^)]*\))?\s*",
            r["공지_소요시간"],
        )
        day = date.fromisoformat(r["날짜"])
        ticket = tickets.get(day)
        for start in filter(None, r["KSPO_시작시각"].split("|")):
            minutes = int(duration[1]) if duration else None
            if (ticket and ticket["행사ID"] == r.get("행사ID")
                    and start == ticket["예매시작_KST"] and ticket["현장공지_러닝타임_분"]):
                listed = int(ticket["현장공지_러닝타임_분"])
                if minutes is not None and minutes != listed:
                    raise ValueError(f"공원·예매처 소요시간 불일치 {day}")
                minutes = listed
            if minutes is not None:
                h, m = map(int, start.split(":"))
                ends[day].append(h + (m + minutes) / 60)
    return ends


def end_features(dates, hours, ends):
    knots = np.arange(-2, 4)
    x = np.zeros((len(dates), len(knots)))
    for i, (day, hour) in enumerate(zip(dates, hours)):
        for lag in (0, 1):
            for end in ends.get(day - timedelta(days=lag), ()):
                x[i] += np.maximum(0, 1 - np.abs(hour + 24 * lag - end - knots))
    return x


def train_days(days, start, labels, artist):
    # Exclude artist and festivals plus the next day's potential spillover.
    excluded = {day for day, label in labels.items() if label in (artist, None)}
    return {
        d
        for d in days
        if d < start and d not in excluded and d - timedelta(days=1) not in excluded
    }


def parse_starts(value):
    times = []
    for item in filter(None, value.split("|")):
        if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", item):
            raise ValueError(f"시작 시각 오류 {item}")
        h, m = map(int, item.split(":"))
        times.append(h + m / 60)
    return sorted(times)


def comparable_concerts(training, target, starts, nearby, labels, evening, rows, y, *,
                        layout_distances=None):
    """Recent weekday background plus a partially pooled event-day uplift."""
    clean = sorted(d for d in training if np.isfinite(y[evening[d]]).all())
    background = {}
    for w in range(7):
        days = [d for d in clean if d.weekday() == w and d not in labels]
        if not days:
            days = [d for d in clean if d.weekday() == w]
        background[w] = np.mean([y[evening[d]] for d in days[-8:]], axis=0)

    if not starts or nearby < 0:
        raise ValueError("공연 시작 시각과 사전에 공지된 주변 행사 수가 필요합니다.")
    by_artist = defaultdict(list)
    for d in clean:
        if not labels.get(d):
            continue
        row = rows[evening[d][0]]
        hist_starts = parse_starts(row["KSPO_사전시작시각"])
        hist_nearby = int(row["주변행사수_전날공지"])
        if not hist_starts:
            continue
        distance = abs(starts[-1] - hist_starts[-1]) + abs(
            len(starts) - len(hist_starts)
        )
        distance += (target.weekday() != d.weekday()) + (
            (target.weekday() >= 5) != (d.weekday() >= 5)
        )
        distance += 0.5 * abs(nearby - hist_nearby)
        by_artist[labels[d]].append(
            (1 / (1 + distance) ** 2, y[evening[d]] - background[d.weekday()], d)
        )
    # Use an equal vote per equally similar artist, even if a tour ran for many nights.
    weighted = np.zeros_like(background[target.weekday()])
    weight = 0.0
    known = []
    for shows in by_artist.values():
        weights, changes, days = zip(*shows)
        relevance = max(weights)
        weighted += relevance * np.average(changes, axis=0, weights=weights)
        weight += relevance
        if layout_distances:
            for w, change, day in zip(weights, changes, days):
                if day in layout_distances:
                    known.append((relevance * w / sum(weights), change, layout_distances[day]))
    # Redistribute only the weight already assigned to mapped concerts; missing
    # maps and the weekday background retain their existing contributions.
    if known:
        votes, curves, distances = zip(*known)
        if max(distances) > min(distances):
            adjusted = np.asarray(votes) / (1 + np.asarray(distances)) ** 2
            weighted += sum(votes) * (np.average(curves, axis=0, weights=adjusted)
                                      - np.average(curves, axis=0, weights=votes))
    return background[target.weekday()] + weighted / (1.0 + weight)


def metrics(observed, pred):
    change, pred_change = np.diff(observed), np.diff(pred)
    # Ties match the nearest tied peak interval. Missing negative changes get no peak score.
    peak_error = None
    if min(change) < 0 and min(pred_change) < 0:
        peak_error = min(
            abs(int(i) - int(j))
            for i in np.flatnonzero(change == min(change))
            for j in np.flatnonzero(pred_change == min(pred_change))
        )
    return dict(
        zip(
            METRICS,
            (
                float(np.mean(abs(pred - observed))),
                float(np.mean(abs(pred_change - change))),
                peak_error,
            ),
        )
    )


def inputs(folder, extra_history=None):
    rows = records(folder / "2025_오륜동_시간별인구_공연일정.csv")
    if extra_history is not None:
        earlier = records(extra_history)
        if not earlier or any(r["날짜"] >= rows[0]["날짜"] or r["행정동코드"] != "11710566" for r in earlier):
            raise ValueError("추가 이력은 기존 이력보다 이른 오륜동 자료여야 합니다.")
        keys = [(r["날짜"], int(r["시각"])) for r in earlier]
        if keys != sorted(set(keys)):
            raise ValueError("추가 이력의 날짜와 시각은 중복 없이 정렬돼야 합니다.")
        rows = earlier + rows
    dates = [date.fromisoformat(r["날짜"]) for r in rows]
    hours = [int(r["시각"]) for r in rows]
    evening = defaultdict(list)
    labels, scheduled = {}, set()
    for i, (r, d, h) in enumerate(zip(rows, dates, hours)):
        if r["KSPO_ID"]:
            labels[d] = (r["가수"] or None) if "가수" in r else ARTISTS[r["KSPO_ID"]]
        if r["KSPO_사전시작시각"]:
            scheduled.add(d)
        if 17 <= h <= 23:
            evening[d].append(i)
    y = np.array([float(r["내국인생활인구"] or "nan") for r in rows])
    return rows, dates, hours, evening, labels, scheduled, y


def evaluate(folder, out):
    rows, dates, hours, evening, labels, scheduled, y = inputs(folder)
    ends = planned_ends(records(folder / "공원_공연일정.csv"))
    ref = importlib.util.spec_from_file_location(
        "population_2025", folder / "학습_평가.py"
    )
    original = importlib.util.module_from_spec(ref)
    ref.loader.exec_module(original)
    x, _, _, strata = original.features(rows)
    full_x = np.column_stack((x, end_features(dates, hours, ends)))
    details = []
    for quarter in (4, 7, 10):
        start = date(2025, quarter, 1)
        stop = date(2026, 1, 1) if quarter == 10 else date(2025, quarter + 3, 1)
        by_artist = defaultdict(list)
        for d, a in labels.items():
            if a and d in scheduled and start <= d < stop:
                by_artist[a].append(d)
        for artist, shows in sorted(by_artist.items()):
            training = train_days(
                set(dates), start - timedelta(days=30), labels, artist
            )
            train = np.array([d in training for d in dates]) & np.isfinite(y)
            weekday = np.array([y[train & (strata == s)].mean() for s in range(168)])
            forecasts = [
                weekday[strata],
                original.model(x, y, strata, train)[0],
                original.model(full_x, y, strata, train)[0],
            ]
            for d in sorted(shows):
                ix = evening[d]
                if [hours[i] for i in ix] != list(range(17, 24)):
                    raise ValueError(f"저녁 관측 누락 {d}")
                if not np.isfinite(y[ix]).all():
                    continue
                nightly = [f[ix] for f in forecasts]
                context = rows[ix[0]]
                starts = parse_starts(context["KSPO_사전시작시각"])
                nearby = int(context["주변행사수_전날공지"])
                nightly.append(
                    comparable_concerts(
                        training, d, starts, nearby, labels, evening, rows, y
                    )
                )
                recent = sorted(
                    t
                    for t in training
                    if t.weekday() == d.weekday() and np.isfinite(y[evening[t]]).all()
                )[-8:]
                nightly.append(np.mean([y[evening[t]] for t in recent], axis=0))
                for method, prediction in zip(MODELS, nightly, strict=True):
                    row = dict(
                        공연일=d,
                        가수=artist,
                        행사ID=rows[ix[0]]["KSPO_ID"],
                        방법=method,
                        학습마지막날=max(training),
                        예정종료가용=int(d in ends),
                    )
                    details.append(row | metrics(y[ix], prediction))
    write_rows(out / "시간별_공연일별오차.csv", details)
    summary = []
    for method in MODELS:
        data = [r for r in details if r["방법"] == method]
        artists = sorted({r["가수"] for r in data})
        vals = dict(
            방법=method,
            가수그룹수=len(artists),
            공연일수=len(data),
            예정종료가용일=sum(r["예정종료가용"] for r in data),
        )
        for metric in METRICS:
            groups = [
                [r[metric] for r in data if r["가수"] == a and r[metric] is not None]
                for a in artists
            ]
            vals[metric] = round(mean(mean(g) for g in groups if g), 3)
            vals[metric + "_평가일수"] = sum(map(len, groups))
        summary.append(vals)
    write_rows(out / "시간별_가수동일가중_요약.csv", summary)
    artist_scores = []
    for artist in artists:
        score = dict(가수=artist)
        for method in MODELS:
            shows = [r for r in details if r["방법"] == method and r["가수"] == artist]
            score["공연일수"] = len(shows)
            score[method + "_저녁인구_MAE_명"] = round(
                mean(r[METRICS[0]] for r in shows), 2
            )
        artist_scores.append(score)
    write_rows(out / "시간별_가수별비교.csv", artist_scores)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--forecast-date", type=date.fromisoformat, help="새 공연일 YYYY-MM-DD"
    )
    parser.add_argument("--layout-id", help="공연일과 일치하는 판매 배치 ID")
    parser.add_argument("--layout-features", choices=("zones", "mode", "both"), default="both",
                        help="판매 구역만, 플로어 유형만 또는 두 변수 모두 사용")
    parser.add_argument("--layout-catalog", type=Path, default=ticket_layouts.CATALOG)
    parser.add_argument("--artist", help="학습에서 제외할 대표 가수명")
    parser.add_argument("--starts", help="공지 시작 시각. 여러 회차는 |로 연결")
    parser.add_argument("--nearby", type=int, help="전날까지 공지된 주변 행사 수")
    parser.add_argument("--extra-history", type=Path, help="새 회차 예측에 함께 쓸 이전 연도 오륜동 일정·인구 CSV")
    args = parser.parse_args()
    if args.layout_id and not args.forecast_date:
        parser.error("--layout-id에는 --forecast-date가 필요합니다.")
    if args.layout_features != "both" and not args.layout_id:
        parser.error("--layout-features에는 --layout-id가 필요합니다.")
    if args.extra_history and not args.forecast_date:
        parser.error("두 학습기간 비교는 compare_history_years.py로 실행하세요.")
    args.out.mkdir(parents=True, exist_ok=True)
    if args.forecast_date:
        if not args.artist or not args.starts or args.nearby is None:
            parser.error(
                "--forecast-date에는 --artist, --starts, --nearby가 필요합니다."
            )
        rows, dates, _, evening, labels, _, y = inputs(args.data_dir, args.extra_history)
        canonical = {artist_id(a): a for a in labels.values() if a}
        training = train_days(
            set(dates),
            args.forecast_date - timedelta(days=30),
            labels,
            canonical.get(artist_id(args.artist), args.artist),
        )
        if not training or len({d.weekday() for d in training}) != 7:
            parser.error("예측에 쓸 과거 요일 자료가 부족합니다.")
        distances = None
        if args.layout_id:
            layouts = ticket_layouts.read_catalog(args.layout_catalog)
            target = ticket_layouts.available(layouts, args.layout_id, args.forecast_date)
            if target is None:
                parser.error("공연 전 확인된 해당 회차의 좌석 배치가 없습니다.")
            distances = ticket_layouts.compare_days(ticket_layouts.by_day(layouts), target, training, args.layout_features)
        preds = comparable_concerts(
            training,
            args.forecast_date,
            parse_starts(args.starts),
            args.nearby,
            labels,
            evening,
            rows,
            y,
            layout_distances=distances,
        )
        result = [
            dict(
                날짜=args.forecast_date,
                가수=args.artist,
                시각=h,
                생활인구_예측_명=round(n),
                학습마지막날=max(training),
                공지시작=args.starts,
                공지주변행사수=args.nearby,
                **({"예매배치ID": args.layout_id, "배치변수": args.layout_features} if args.layout_id else {}),
            )
            for h, n in zip(range(17, 24), preds)
        ]
        write_rows(args.out / f"{args.forecast_date}_생활인구_예측.csv", result)
    else:
        evaluate(args.data_dir, args.out)
