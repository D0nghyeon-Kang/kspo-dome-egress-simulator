"""Chronological unseen-artist comparison of scheduled, staged, and selected show ends."""

import argparse
from collections import defaultdict
from datetime import timedelta
from pathlib import Path
from statistics import mean

from . import evaluate_selective_tail as prior, evaluate_staged_population as evaluation
from . import nearby_egress as nearby, staged_population as model, unseen_artist as park

OUT = park.DATA / "공연전_종료보정량_시간순검증"
METHODS = (model.BASE, model.COMBINED, model.ADAPTIVE)
METRICS = (
    "시계50절대오차_분",
    "시계90절대오차_분",
    "시계5분곡선_MAE_pctp",
    "50늦은분만_분",
)


def summary(rows):
    by_kind = defaultdict(list)
    for r in rows:
        if r["중심가정"]:
            by_kind[r["관측근거"]].append(r)
    summaries = []
    for kind, group in by_kind.items():
        for metric in METRICS:
            scores = {}
            for method in METHODS:
                by_artist = defaultdict(list)
                for row in group:
                    if row["모델"] == method:
                        by_artist[row["가수"]].append(row[metric])
                scores[method] = mean(mean(v) for v in by_artist.values())
            summaries.append(
                {
                    "관측근거": kind,
                    "가수수": len(by_artist),
                    "회차수": sum(map(len, by_artist.values())),
                    "지표": metric,
                    **scores,
                    "기본대비_감소": scores[model.BASE] - scores[model.ADAPTIVE],
                    "종전결합대비_감소": scores[model.COMBINED]
                    - scores[model.ADAPTIVE],
                }
            )
    return summaries


def run(out=OUT):
    history, sessions = model.end_history(), park.load_sessions(park.HISTORY)
    dates, parking = nearby.calendar(), park.records(nearby.REFERENCE)
    scores, curves, selection, coverage = [], [], [], []
    for (start, artist, tour), observations in sorted(
        prior.observations(sessions).items()
    ):
        cutoff = start - timedelta(microseconds=1)
        donors = [
            s
            for s in sessions
            if s["available"] <= cutoff
            and park.artist_id(s["artist"]) != park.artist_id(artist)
            and park.normal(s["tour"]) != park.normal(tour)
        ]
        keys = {
            "공연일": start.date(),
            "가수": artist,
            "투어": tour,
            "관측근거": observations[0]["kind"],
        }
        coverage.append(
            {
                **keys,
                "자료마감_KST": cutoff,
                "채점가능": bool(donors),
                "근거": "타가수 인구 학습 가능"
                if donors
                else "공연 전 타가수 확인종료 인구 학습자료 없음",
            }
        )
        if not donors:
            continue
        title, planned = model.notice(start, tour)
        forecasts, audit = model.forecast(
            donors,
            history,
            artist,
            tour,
            start,
            planned,
            title,
            cutoff,
            dates,
            parking,
            choose_delay=True,
        )
        for candidate in audit["후보별50비용"]:
            selection.append(
                {
                    **keys,
                    **candidate,
                    "선택": candidate["보정_분"] == audit["선택보정_분"],
                    "종료학습일": "|".join(audit["종료학습_공연일"]),
                    "확인인구학습": "|".join(audit["확인인구_학습회차"]),
                    "부분인구학습일": "|".join(audit["부분인구_학습일"]),
                }
            )
        for method in METHODS:
            forecast = forecasts[method]
            correction = (
                (forecast.end - planned).total_seconds() / 60 if planned else None
            )
            for obs in observations:
                result = evaluation.score(forecast, obs)
                scores.append(
                    {
                        **keys,
                        "모델": method,
                        "중심가정": obs["central"],
                        "공지종료_KST": planned,
                        "공지대비보정_분": correction,
                        **result,
                        "50늦은분만_분": max(0.0, result["시계50부호오차_분"]),
                    }
                )
                if obs["central"]:
                    for minute, level in obs["curve"]:
                        when = obs["end"] + timedelta(minutes=minute)
                        elapsed = (when - forecast.end).total_seconds() / 60
                        curves.append(
                            {
                                **keys,
                                "모델": method,
                                "기준시각_KST": when,
                                "관측_pct": level * 100,
                                "예측_pct": 100
                                * park.fraction(forecast.marks, elapsed),
                            }
                        )
    out.mkdir(parents=True, exist_ok=True)
    for name, records in (
        ("회차별_예측과오차", scores),
        ("시간순_요약", summary(scores)),
        ("5분곡선", curves),
        ("보정후보와_학습근거", selection),
        ("채점가능회차", coverage),
    ):
        if records:
            park.write_rows(out / f"{name}.csv", records)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=OUT)
    run(parser.parse_args().out)
