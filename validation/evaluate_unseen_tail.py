"""Replay unseen-artist park forecasts, with distinct confirmed-end and pre-show clock evaluations."""

import argparse
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from statistics import mean

if __package__:
    from . import unseen_artist as u, nearby_egress as nearby
else:
    import unseen_artist as u
    import nearby_egress as nearby


CONFIRMED = "가수제외_확인종료조건부"
FORWARD = "과거만_확인종료조건부"
CLOCK = "과거만_예정종료로시계예측_확인종료관측"
SCHEDULED = "과거만_예정종료로시계예측_예정종료관측"
METRICS = ("50_절대오차_분", "90_절대오차_분", "5분곡선_MAE_pctp")


def cases(sessions):
    end_meta = {
        r["회차"]: r
        for r in u.records(u.ROOT / "data/raw/kopis_v1/confirmed_end_history.csv")
    }
    for s in sessions:
        yield CONFIRMED, s, s["end"], None
        if not any(
            x["available"] <= s["start"]
            and u.artist_id(x["artist"]) != u.artist_id(s["artist"])
            and u.normal(x["tour"]) != u.normal(s["tour"])
            for x in sessions
        ):
            continue
        yield FORWARD, s, s["end"], s["start"]
        planned = end_meta.get(s["show"], {}).get("공식예정종료_KST")
        if planned:
            yield CLOCK, s, u.kst(planned), s["start"]
    # No confirmed end: this case provides evaluation outcomes only, never history.
    planned = datetime(2026, 11, 28, 20, 10)
    points = u.read_observations(u.DATA / "1128_조용필_예정종료_검증전용.csv")
    marks, curve = u.observed_profile(points, planned)
    target = dict(
        show="1128_조용필",
        artist="조용필",
        tour="PF301499",
        start=datetime(2026, 11, 28, 18),
        end=planned,
        marks=marks,
        curve=curve,
    )
    yield SCHEDULED, target, planned, datetime(2026, 11, 28, 17, 19)


def score_pair(sessions, case, dates, reference):
    protocol, target, anchor, cutoff = case
    artist, tour = target["artist"], target["tour"]
    baseline, _, used = u.fit(sessions, artist, tour, cutoff)
    candidate, _, improved_used = nearby.predict(
        sessions, artist, tour, target["start"], anchor, cutoff, dates, reference
    )
    if improved_used != used:
        raise ValueError("모델 간 학습 회차 불일치")
    eligible = nearby.eligible_reference(reference, artist, tour, cutoff)
    offset = (target["end"] - anchor).total_seconds() / 60
    rows = []
    for method, marks in [("기존", baseline), ("후반보정", candidate)]:
        row = dict(
            검증=protocol,
            회차=target["show"],
            가수=artist,
            방법=method,
            예측기준_KST=anchor,
            관측기준_KST=target["end"],
            자료마감_KST=cutoff or "회고",
            인구학습회차="|".join(used),
            출차참고일수=len(eligible) if method == "후반보정" else 0,
            관측시점수=len(target["curve"]),
        )
        for q in (50, 90):
            i = q // 10 - 1
            err = marks[i] - offset - target["marks"][i]
            row[f"{q}_예측경과_분"] = marks[i]
            row[f"{q}_관측경과_분"] = target["marks"][i]
            row[f"{q}_시각오차_분"] = err
            row[f"{q}_절대오차_분"] = abs(err)
        row[METRICS[2]] = u.curve_mae(marks, target["curve"], offset)
        rows.append(row)
    return rows


def summary(rows):
    result = []
    for protocol in dict.fromkeys(r["검증"] for r in rows):
        data = [r for r in rows if r["검증"] == protocol]
        methods = {}
        for method in ("기존", "후반보정"):
            artists = defaultdict(list)
            for r in data:
                if r["방법"] == method:
                    artists[r["가수"]].append(r)
            methods[method] = {
                m: mean(mean(r[m] for r in a) for a in artists.values())
                for m in METRICS
            }
        for m in METRICS:
            b, c = methods["기존"][m], methods["후반보정"][m]
            result.append(
                dict(
                    검증=protocol,
                    가수수=len(artists),
                    회차수=len(data) // 2,
                    지표=m,
                    기존=b,
                    후반보정=c,
                    오차감소=b - c,
                    감소율_pct=100 * (b - c) / b if b else None,
                )
            )
    return result


def run(out, history=u.HISTORY, calendar=nearby.CALENDAR):
    out.mkdir(parents=True, exist_ok=True)
    sessions, reference = u.load_sessions(history), u.records(nearby.REFERENCE)
    targets = list(cases(sessions))
    dates = nearby.calendar(calendar)
    details = [
        r for case in targets for r in score_pair(sessions, case, dates, reference)
    ]
    u.write_rows(out / "후반보정_회차별.csv", details)
    u.write_rows(out / "후반보정_비교요약.csv", summary(details))
    components = []
    for label, calendar_only, parking_only in [
        ("출차후반만", {}, reference),
        ("주변일정만", dates, []),
        ("둘다", dates, reference),
    ]:
        parts = [
            r
            for case in targets
            for r in score_pair(sessions, case, calendar_only, parking_only)
        ]
        components.extend(dict(적용=label, **r) for r in summary(parts))
    u.write_rows(out / "후반보정_요인별.csv", components)
    sensitivity = []
    for delta in (-30, 0, 30):
        dates = nearby.calendar(calendar, delta)
        for case in targets:
            if case[0] == FORWARD:
                continue
            row = score_pair(sessions, case, dates, reference)[1]
            sensitivity.append(dict(미기재공연_가정시간_분=120 + delta, **row))
    u.write_rows(out / "후반보정_일정민감도.csv", sensitivity)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=u.DATA)
    parser.add_argument("--calendar", type=Path, default=nearby.CALENDAR)
    args = parser.parse_args()
    run(args.out, calendar=args.calendar)
