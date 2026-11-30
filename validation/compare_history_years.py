"""Hold target days, artist exclusions, cutoff and forecasting rule fixed; change only history."""

import argparse
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from statistics import mean

import numpy as np

if __package__:
    from . import evaluate_unseen_hourly as hourly, unseen_artist as u
else:
    import evaluate_unseen_hourly as hourly
    import unseen_artist as u


def evening_scores(folder, extra, label):
    rows, dates, _, evening, artists, scheduled, y = hourly.inputs(folder, extra)
    days = set(dates)
    result = []
    for day, artist in sorted(artists.items()):
        if (
            not artist
            or not date(2025, 4, 1) <= day < date(2026, 1, 1)
            or day not in scheduled
        ):
            continue
        quarter = date(2025, 1 + 3 * ((day.month - 1) // 3), 1)
        training = hourly.train_days(
            days, quarter - timedelta(days=30), artists, artist
        )
        assert all(artists.get(t) != artist for t in training)
        ix = evening[day]
        if not np.isfinite(y[ix]).all():
            continue
        r = rows[ix[0]]
        pred = hourly.comparable_concerts(
            training,
            day,
            hourly.parse_starts(r["KSPO_사전시작시각"]),
            int(r["주변행사수_전날공지"]),
            artists,
            evening,
            rows,
            y,
        )
        result.append(
            dict(
                학습기간=label,
                공연일=day,
                가수=artist,
                학습최종일=max(training),
                **hourly.metrics(y[ix], pred),
            )
        )
    return result


def compare(folder, source, out):
    first = evening_scores(folder, None, "2025")
    second = evening_scores(folder, source, "2024+2025")
    assert [(r["공연일"], r["가수"]) for r in first] == [
        (r["공연일"], r["가수"]) for r in second
    ]
    details = first + second
    u.write_rows(out / "시간별_연도추가_공연일별.csv", details)
    result = []
    for metric in hourly.METRICS:
        groups = defaultdict(list)
        for a, b in zip(first, second):
            if a[metric] is not None and b[metric] is not None:
                groups[a["가수"]].append((a[metric], b[metric]))
        per_artist = [
            (mean(a for a, _ in g), mean(b for _, b in g)) for g in groups.values()
        ]
        old, new = map(mean, zip(*per_artist))
        result.append(
            dict(
                지표=metric,
                가수수=len(groups),
                평가일수=sum(map(len, groups.values())),
                기존2025=old,
                추가2024_2025=new,
                오차감소=old - new,
                개선가수수=sum(b < a for a, b in per_artist),
            )
        )
    u.write_rows(out / "시간별_연도추가_요약.csv", result)
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data-dir", required=True, type=Path)
    p.add_argument("--extra-history", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    a = p.parse_args()
    a.out.mkdir(exist_ok=True, parents=True)
    compare(a.data_dir, a.extra_history, a.out)
