"""Predict Olympic Park net population decrease for an unseen headliner. All CLI times are KST."""

import argparse
import csv
import json
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from statistics import mean, median
from zoneinfo import ZoneInfo

if __package__:
    from . import compare_population as cp
else:
    import compare_population as cp

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data/processed/population"
HISTORY = DATA / "confirmed_sessions.csv"
LEVELS = range(10, 101, 10)
KST = ZoneInfo("Asia/Seoul")


def records(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def write_rows(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def kst(value):
    t = datetime.fromisoformat(value)
    return t.astimezone(KST).replace(tzinfo=None) if t.tzinfo else t


def observed_profile(points, end):
    floor = end.replace(minute=5 * (end.minute // 5), second=0, microsecond=0)
    required = {floor + timedelta(minutes=m) for m in range(-5, 96, 5)}
    by_time = {p[0]: p for p in points if p[0] in required}
    missing = required - by_time.keys()
    if missing:
        raise ValueError(f"5분 관측 누락 {len(missing)}개 (첫 누락 {min(missing)})")
    if any(not 0 <= lo <= hi for _, lo, hi, _ in by_time.values()):
        raise ValueError("인구 범위 오류")
    outcome = cp.observed_curve(sorted(by_time.values()), end, 90)
    curve = [(m, f) for m, f, _ in outcome["curve"]]
    crossings = [cp.time_to(curve, q / 100) for q in LEVELS]
    if outcome["drop"] <= 0 or None in crossings:
        raise ValueError("공원 순감소를 확인할 수 없습니다.")
    return crossings, curve


def observe(points, end):
    return observed_profile(points, end)[0]


def load_sessions(path, *, exclude_artist=None, exclude_tour=None):
    sessions = []
    seen = set()
    for row in records(path):
        if (
            exclude_artist and artist_id(row["가수"]) == artist_id(exclude_artist)
        ) or (exclude_tour and normal(row["투어ID"]) == normal(exclude_tour)):
            continue
        key = row["회차"]
        if key in seen:
            raise ValueError(f"중복 회차 {key}")
        seen.add(key)
        points = []
        for obs in records(path.parent / row["관측CSV"]):
            lo, hi = float(obs["최소인구"]), float(obs["최대인구"])
            points.append((kst(obs["기준시각_KST"]), lo, hi, (lo + hi) / 2))
        end = kst(row["확인종료_KST"])
        available = kst(row["사용가능_KST"])
        if available < end + timedelta(minutes=95):
            raise ValueError(f"수집·종료 확인 가용 시각 오류 {key}")
        marks, curve = observed_profile(points, end)
        sessions.append(
            dict(
                show=key,
                artist=row["가수"],
                tour=row["투어ID"],
                start=kst(row["공식시작_KST"]),
                available=available,
                marks=marks,
                end=end,
                curve=curve,
            )
        )
    return sessions


def normal(name):
    return " ".join(name.casefold().split())


def artist_id(name):
    key = "".join(c for c in normal(name) if c.isalnum())
    aliases = {
        "roykim": "로이킴",
        "우즈": "woodz",
        "조승연": "woodz",
        "엑소": "exo",
        "투모로우바이투게더": "txt",
        "tomorrowxtogether": "txt",
        "투바투": "txt",
        "제이홉": "jhope",
        "몬스타엑스": "monstax",
        "라이즈": "riize",
        "하이라이트": "highlight",
        "kimdongryul": "김동률",
        "nahoona": "나훈아",
        "choyongpil": "조용필",
        "조용필위대한탄생": "조용필",
        "조용필과위대한탄생": "조용필",
        "joyongpil": "조용필",
        "iu": "아이유",
        "지오디": "god",
        "sungsikyung": "성시경",
        "leemoonsae": "이문세",
        "leemoonse": "이문세",
        "day6": "day6",
        "데이식스": "day6",
        "ive": "ive",
        "아이브": "ive",
        "레드벨벳": "redvelvet",
        "트와이스": "twice",
        "엔하이픈": "enhypen",
        "younha": "윤하",
        "theboyz": "theboyz",
        "더보이즈": "theboyz",
        "shinee": "shinee태민",
        "샤이니": "shinee태민",
        "태민": "shinee태민",
        "taemin": "shinee태민",
        "에스파": "aespa",
        "제로베이스원": "zerobaseone",
        "zb1": "zerobaseone",
        "davichi": "다비치",
        "taeyeon": "태연",
        "baekhyun": "백현",
        "christopher": "크리스토퍼",
    }
    return aliases.get(key, key)


def fit(sessions, artist, tour, as_of, *, transform=None):
    if not artist_id(artist) or not normal(tour):
        raise ValueError("가수와 투어 ID가 필요합니다.")
    groups = defaultdict(list)
    used = []
    for s in sessions:
        if artist_id(s["artist"]) == artist_id(artist) or normal(s["tour"]) == normal(
            tour
        ):
            continue
        if as_of is not None and s["available"] > as_of:
            continue
        groups[artist_id(s["artist"])].append(transform(s) if transform else s["marks"])
        used.append(s["show"])
    if not used:
        raise ValueError("이 시점에 사용 가능한 다른 가수의 관측이 없습니다.")
    # Multiple nights by one artist count as one reference.
    artists = [[median(col) for col in zip(*shows)] for shows in groups.values()]
    marks = [median(col) for col in zip(*artists)]
    bounds = [(min(col), max(col)) for col in zip(*artists)]
    return marks, bounds, used


def fraction(marks, minute):
    if minute <= 0:
        return 0.0
    left_t, left_q = 0, 0
    for t, q in zip(marks, LEVELS):
        if minute < t:
            return (left_q + (q - left_q) * (minute - left_t) / (t - left_t)) / 100
        left_t, left_q = t, q
    return 1.0


def evaluation(sessions):
    rows = []
    for s in sessions:
        for method, cutoff in [
            ("가수통째제외_회고", None),
            ("가수통째제외_과거만", s["start"]),
        ]:
            try:
                marks, _, used = fit(sessions, s["artist"], s["tour"], cutoff)
            except ValueError:
                if cutoff is None:
                    raise
                continue
            row = dict(
                검증=method, 회차=s["show"], 가수=s["artist"], 학습회차="|".join(used)
            )
            for level in (50, 90):
                i = level // 10 - 1
                row[f"실측{level}_분"] = round(s["marks"][i], 3)
                row[f"예측{level}_분"] = round(marks[i], 3)
                row[f"예측빼기실측{level}_분"] = round(marks[i] - s["marks"][i], 3)
            rows.append(row)
    return rows


def score(frozen, points, end):
    start = kst(frozen["예정시작_KST"])
    anchor = kst(frozen.get("예측종료_KST") or frozen["예정종료_KST"])
    if not (
        kst(frozen["생성_KST"]) < start < end
        and abs((end - anchor).total_seconds()) < 12 * 3600
    ):
        raise ValueError("회차와 고정 시각, 확인 종료를 확인하세요.")
    observed, curve = observed_profile(points, end)
    rows = []
    for q in (50, 90):
        row = next(r for r in frozen["분위별예측"] if r["순감소율"] == q / 100)
        minutes = observed[q // 10 - 1]
        actual = end + timedelta(minutes=minutes)
        clock_error = (kst(row["예상_KST"]) - actual).total_seconds() / 60
        rows.append(
            dict(
                가수=frozen["가수"],
                순감소율=q / 100,
                예측_KST=row["예상_KST"],
                관측_KST=actual.isoformat(timespec="seconds"),
                시계시각오차_분=round(clock_error, 3),
                종료후경과오차_분=round(row["종료후_분"] - minutes, 3),
            )
        )
    entries = {r["순감소율"]: r["종료후_분"] for r in frozen["분위별예측"]}
    if all(q / 100 in entries for q in LEVELS):
        marks = [entries[q / 100] for q in LEVELS]
        offset = (end - anchor).total_seconds() / 60
        for row in rows:
            row["종료후_5분곡선_MAE_pctp"] = curve_mae(marks, curve)
            row["시계기준_5분곡선_MAE_pctp"] = curve_mae(marks, curve, offset)
    return rows


def curve_mae(marks, observed_curve, offset=0):
    return 100 * mean(
        abs(fraction(marks, m + offset) - value) for m, value in observed_curve
    )


def read_observations(path):
    latest = {}
    for r in records(path):
        if "기준시각_KST" in r:
            t = kst(r["기준시각_KST"])
            fetched, lo, hi = t, float(r["최소인구"]), float(r["최대인구"])
        else:
            if r["status"] != "ok" or r["area_cd"] != "POI127" or not r["ppltn_time"]:
                continue
            t, fetched = kst(r["ppltn_time"]), kst(r["fetched_at_kst"])
            lo, hi = float(r["ppltn_min"]), float(r["ppltn_max"])
        if t not in latest or fetched > latest[t][0]:
            latest[t] = (fetched, (t, lo, hi, (lo + hi) / 2))
    return [point for _, point in latest.values()]


def main():
    if __package__:
        from . import nearby_egress as nearby, ticket_layouts
    else:
        import nearby_egress as nearby
        import ticket_layouts
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", type=Path, default=HISTORY)
    commands = parser.add_subparsers(dest="command", required=True)
    evaluate = commands.add_parser("evaluate")
    evaluate.add_argument("--out", type=Path, required=True)
    predict = commands.add_parser("predict")
    staged_methods = ("staged-tail", "adaptive-end")
    predict.add_argument("--method", choices=("tail", "legacy", "seat-layout", "archive-tail", "selective-tail", *staged_methods), default="tail")
    predict.add_argument("--end", help="공식 예정 종료 KST. staged-tail·adaptive-end는 미공고 시 생략 가능")
    predict.add_argument("--title", help="staged-tail·adaptive-end에 사용할 사전 공지 공연명")
    predict.add_argument("--layout-id", help="예매 배치 ID (현재 공연의 좌석 공지)")
    predict.add_argument("--layout-catalog", type=Path, default=ticket_layouts.CATALOG)
    predict.add_argument("--calendar", type=Path, default=nearby.CALENDAR)
    for key in ("artist", "tour", "start", "out"):
        predict.add_argument(
            "--" + key, required=True, type=Path if key == "out" else str
        )
    scoring = commands.add_parser("score")
    scoring.add_argument("--frozen", type=Path, required=True)
    scoring.add_argument("--csv", type=Path, required=True)
    scoring.add_argument("--confirmed-end", required=True)
    scoring.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "score":
        if args.out.resolve() in (args.frozen.resolve(), args.csv.resolve()):
            parser.error("점수 CSV에는 별도 출력 경로가 필요합니다.")
        frozen = json.loads(args.frozen.read_text(encoding="utf-8"))
        write_rows(
            args.out,
            score(frozen, read_observations(args.csv), kst(args.confirmed_end)),
        )
        return
    if args.command == "predict" and args.method in staged_methods:
        sessions = load_sessions(args.history, exclude_artist=args.artist, exclude_tour=args.tour)
    else:
        sessions = load_sessions(args.history)
    if args.command == "evaluate":
        write_rows(args.out, evaluation(sessions))
        return
    now = datetime.now(KST).replace(tzinfo=None)
    start, end = kst(args.start), kst(args.end) if args.end else None
    if end is None and args.method not in staged_methods:
        parser.error("이 방법에는 --end 공식 예정 종료가 필요합니다.")
    if args.title and args.method not in staged_methods:
        parser.error("--title은 --method staged-tail 또는 adaptive-end와 사용하세요.")
    if now >= start or (end is not None and start >= end):
        parser.error("공연 시작 전이며 예정 종료가 시작 이후여야 합니다.")
    details = {}
    if args.layout_id and args.method != "seat-layout":
        parser.error("--layout-id는 --method seat-layout과 사용하세요.")
    planned = end
    if args.method in staged_methods:
        if __package__:
            from . import staged_population as staged
        else:
            import sys
            sys.path.insert(0, str(ROOT))
            from validation import staged_population as staged
        title, published = staged.notice(start, args.tour)
        planned = end or published
        predictions, details = staged.forecast(
            sessions, staged.end_history(), args.artist, args.tour, start, planned,
            args.title or title, now, nearby.calendar(args.calendar), records(nearby.REFERENCE),
            choose_delay=args.method == "adaptive-end",
        )
        chosen = predictions[staged.ADAPTIVE if args.method == "adaptive-end" else staged.COMBINED]
        end, marks = chosen.end, chosen.marks
        used, bounds = details["확인인구_학습회차"], [None] * len(marks)
    elif args.method in ("tail", "seat-layout", "archive-tail", "selective-tail"):
        layouts = target = None
        if args.method == "seat-layout":
            layouts = ticket_layouts.read_catalog(args.layout_catalog)
            target = ticket_layouts.available(layouts, args.layout_id, start.date())
            if args.layout_id and (not target or target.published >= now.date()):
                parser.error("공연 회차와 예측 전날까지 확인 가능한 좌석 공지를 확인하세요.")
            details["예매배치ID"] = args.layout_id

        dates = nearby.calendar(args.calendar)
        reference = nearby.eligible_reference(
            records(nearby.REFERENCE), args.artist, args.tour, now
        )
        marks, bounds, used = nearby.predict(
            sessions, args.artist, args.tour, start, end, now, dates, reference,
            layouts=layouts, target_layout=target
        )
        if args.method in ("archive-tail", "selective-tail"):
            if __package__:
                from . import archive_tail
            else:
                import archive_tail
            labels = archive_tail.archive_labels(args.artist, args.tour, now)
            count = len({artist_id(s["artist"]) for s in sessions if s["show"] in used})
            days = sorted({r["공연일"] for r in labels})
            selected = True
            if args.method == "selective-tail":
                gate = archive_tail.decision(marks, labels)
                selected = gate["보정선택"]
                details.update(gate)
                details["보조후보_공연일"] = days
            if selected:
                marks, bounds = archive_tail.apply(marks, bounds, labels, count)
            details["보조학습_공연일"] = days if selected else []
            details["보조학습_50에서90_분"] = archive_tail.reference_width(labels)
            details["보조자료근거"] = "공원 인구 부분 관측과 현장 러닝타임 환산"
        details.update({
            "출차참고_공연일수": len(reference),
            "출차참고_가수수": len({artist_id(r["가수"]) for r in reference}),
            "출차참고_50에서90_분": nearby.reference_duration(reference),
            "주변일정확인": start.date() in dates,
            "목표일_주변일정": [
                r
                for r in records(args.calendar)
                if r["공연일"] == start.date().isoformat()
            ],
        })
    else:
        marks, bounds, used = fit(sessions, args.artist, args.tour, now)

    def clock(m):
        return (end + timedelta(minutes=m)).isoformat(timespec="seconds")

    result = dict(
        모델=args.method,
        보정근거=details,
        가수=args.artist,
        투어=args.tour,
        생성_KST=now.isoformat(timespec="seconds"),
        예정시작_KST=args.start,
        예정종료_KST=args.end or (planned.isoformat() if planned else None),
        학습회차=used,
        지표="올림픽공원 전체 순감소. 종료 직전 인구 대비 종료 60~90분 후 바닥을 기준으로 정규화",
        분위별예측=[
            dict(
                순감소율=q / 100,
                종료후_분=m,
                예상_KST=clock(m),
                **({"학습가수별중앙값_범위_분": b} if b is not None else {}),
            )
            for q, m, b in zip(LEVELS, marks, bounds)
        ],
        오분곡선=[
            dict(경과분=m, 시각_KST=clock(m), 누적순감소율=fraction(marks, m))
            for m in range(0, 91, 5)
        ],
    )
    if args.method in staged_methods:
        result.update(예측종료_KST=clock(0), 공원50_예측_KST=clock(marks[4]), 공원90_예측_KST=clock(marks[8]))
    if __package__:
        from .run_show import save_prediction
    else:
        from run_show import save_prediction
    save_prediction(args.out, result, per_show=True)


if __name__ == "__main__":
    main()
