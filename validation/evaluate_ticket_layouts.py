"""Paired, chronological ablation of pre-show seating plans. Run as a module."""

import argparse
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from statistics import mean

import numpy as np

from . import evaluate_unseen_hourly as hourly
from . import evaluate_unseen_tail as tail
from . import nearby_egress as nearby
from . import ticket_layouts as seats
from . import unseen_artist as u

POST_CHANGE = "예정종료후3시간내_시간당증감_MAE_명"
POST_PEAK = "예정종료후3시간내_최대순감소시간_오차_시간"
METHODS = {"기존": None, "플로어유형": "mode", "판매구역": "zones", "둘다": "both"}


def training_pool(days, cutoff, labels, keys, day):
    training = hourly.train_days(days, cutoff, labels, labels[day])
    same_tour = {d for d in days if keys[d] == keys[day]}
    return {d for d in training
            if d not in same_tour and d - timedelta(days=1) not in same_tour}


def hourly_replay(folder, layouts, extra_history=None):
    rows, dates, _, evening, artists, scheduled, y = hourly.inputs(
        folder, extra_history
    )
    archived = seats.by_day(layouts)
    keys = {d: rows[ix[0]]["KSPO_ID"] for d, ix in evening.items()}
    ends = hourly.planned_ends(u.records(folder / "공원_공연일정.csv"))
    days = set(dates)
    labels = {
        day: u.artist_id(value) if value else None for day, value in artists.items()
    }
    details = []
    for d in sorted(scheduled):
        artist = artists[d]
        if not artist or not date(2025, 4, 1) <= d < date(2026, 1, 1):
            continue
        ix = evening[d]
        if not np.isfinite(y[ix]).all():
            continue
        quarter = date(d.year, 1 + 3 * ((d.month - 1) // 3), 1)
        training = training_pool(days, quarter - timedelta(days=30), labels, keys, d)
        references = {
            day
            for day in training
            if labels.get(day)
            and day in archived
            and np.isfinite(y[evening[day]]).all()
        }
        target = seats.available(layouts, keys[d], d)
        context = rows[ix[0]]
        arguments = (
            training,
            d,
            hourly.parse_starts(context["KSPO_사전시작시각"]),
            int(context["주변행사수_전날공지"]),
            labels,
            evening,
            rows,
            y,
        )
        end = max(ends[d]) if d in ends else None
        post = [
            h - 17 for h in range(17, 24) if end is not None and end <= h <= end + 3
        ]
        for name, features in METHODS.items():
            dist = (
                seats.compare_days(archived, target, references, features)
                if features
                else {}
            )
            pred = hourly.comparable_concerts(*arguments, layout_distances=dist)
            post_change = post_peak = None
            if len(post) >= 2:
                after = hourly.metrics(y[ix][post], pred[post])
                post_change = after[hourly.METRICS[1]]
                if len(post) >= 3:
                    post_peak = after[hourly.METRICS[2]]
            details.append(
                dict(
                    공연일=d,
                    가수=artist,
                    행사ID=keys[d],
                    배치확인=int(bool(target)),
                    플로어유형=target.mode if target else "미확인",
                    학습마지막날=max(training),
                    다른배치학습일=len(references),
                    다른배치학습일목록="|".join(map(str, sorted(references))),
                    예정종료_시=end,
                    종료후평가시각="|".join(str(i + 17) for i in post),
                    방법=name,
                    저녁예측="|".join(f"{v:.3f}" for v in pred),
                    저녁관측="|".join(f"{v:.3f}" for v in y[ix]),
                    **hourly.metrics(y[ix], pred),
                    **{POST_CHANGE: post_change, POST_PEAK: post_peak},
                )
            )
    return details


def summarize(rows):
    output = []
    for name, chosen in [
        ("전체", rows),
        ("배치확인", [r for r in rows if r["배치확인"]]),
        ("지정석", [r for r in rows if r["플로어유형"] == "지정석"]),
        ("스탠딩", [r for r in rows if r["플로어유형"] == "스탠딩"]),
    ]:
        base = {r["공연일"]: r for r in chosen if r["방법"] == "기존"}
        for method in METHODS:
            for metric in (*hourly.METRICS, POST_CHANGE, POST_PEAK):
                paired = defaultdict(list)
                for row in chosen:
                    if row["방법"] != method:
                        continue
                    b, v = base[row["공연일"]][metric], row[metric]
                    if b is not None and v is not None:
                        paired[row["가수"]].append((b, v))
                if not paired:
                    continue
                scores = [
                    (mean(x for x, _ in pairs), mean(y for _, y in pairs))
                    for pairs in paired.values()
                ]
                b, v = (mean(col) for col in zip(*scores))
                output.append(
                    dict(
                        대상=name,
                        방법=method,
                        지표=metric,
                        가수수=len(scores),
                        공연일수=sum(map(len, paired.values())),
                        기존오차=b,
                        비교오차=v,
                        오차감소=b - v,
                        개선가수수=sum(x - y > 1e-9 for x, y in scores),
                    )
                )
    return output


def park_replay(layouts):
    sessions = u.load_sessions(u.HISTORY)
    reference = u.records(nearby.REFERENCE)
    calendar = nearby.calendar()
    output = []
    for protocol, target, anchor, cutoff in tail.cases(sessions):
        if protocol not in (tail.CLOCK, tail.SCHEDULED):
            continue
        day = target["start"].date()
        # Both forecasts get the same pre-show clock anchor. Confirmed end enters
        # only the scoring offset below; it is never used to produce a forecast.
        key, artist = target["tour"], target["artist"]
        layout = seats.available(layouts, key, day)
        cutoff = target["start"].replace(hour=0, minute=0)
        for method, candidate in [("기존", None), ("둘다", layout)]:
            marks, _, used = nearby.predict(
                sessions,
                artist,
                key,
                target["start"],
                anchor,
                cutoff,
                calendar,
                reference,
                layouts=layouts,
                target_layout=candidate,
            )
            offset = (target["end"] - anchor).total_seconds() / 60
            err50 = marks[4] - offset - target["marks"][4]
            err90 = marks[8] - offset - target["marks"][8]
            output.append(
                dict(
                    공연일=day,
                    회차=target["show"],
                    검증=protocol,
                    방법=method,
                    좌석정보마감=cutoff,
                    예측기준=anchor,
                    학습회차="|".join(used),
                    예측50_분=marks[4],
                    예측90_분=marks[8],
                    시각오차50_분=err50,
                    시각오차90_분=err90,
                    곡선MAE_pct포인트=u.curve_mae(marks, target["curve"], offset),
                )
            )
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--data-dir",
        type=Path,
        required=True,
        help="2025 오륜동 시간별 인구와 사전 일정 폴더",
    )
    parser.add_argument(
        "--extra-history", type=Path, help="선택적 2024년 오륜동 인구·일정 CSV"
    )
    parser.add_argument(
        "--out", type=Path, default=u.ROOT / "data/processed/venue/예매좌석도"
    )
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    layouts = seats.read_catalog()
    rows = hourly_replay(args.data_dir, layouts)
    u.write_rows(args.out / "시간별_회차비교.csv", rows)
    u.write_rows(args.out / "시간별_가수동일가중.csv", summarize(rows))
    u.write_rows(args.out / "공원5분_회차비교.csv", park_replay(layouts))
    if args.extra_history:
        extended = hourly_replay(args.data_dir, layouts, args.extra_history)
        u.write_rows(
            args.out / "2024이력포함_시간별_가수동일가중.csv", summarize(extended)
        )
        u.write_rows(args.out / "2024이력포함_시간별_회차비교.csv", extended)


if __name__ == "__main__":
    main()
