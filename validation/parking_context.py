"""Build pre-show features from dated seat offers and the park's announced sessions."""

from collections import defaultdict
from copy import copy
import json
import re

import numpy as np
import pandas as pd

if __package__:
    from . import select_encore as m, parking_notices as notices
else:
    import select_encore as m
    import parking_notices as notices

OUT = m.e.INPUT / "61회_기본모델"
SEAT = "회당규모_석"
TIMING = ["주변종료_이전", "주변종료_동시", "주변종료_이후"]
CLOCK = r"(?:[01]?\d|2[0-3]):[0-5]\d"
WEEK = "월화수목금토일"


def starts(row, day, rules, holidays):
    times = notices.starts(row, day, rules, holidays)
    if times is not None:
        return times
    text = row["공지_시간원문"].strip()
    dates = notices.dated_starts(re.sub(r"(?:19|20)\d\d년\s*", "", text), day)
    if dates is not None and all(
        int(y) == day.year for y in re.findall(r"((?:19|20)\d\d)년", text)
    ):
        return dates
    if re.fullmatch(CLOCK, text):
        return [text]
    # Parse every clause, so a mixed or ambiguous schedule stays unknown.
    parts = [
        re.fullmatch(
            rf"(?:(\d{{1,2}}))?\(([월화수목금토일])\)\s*({CLOCK}(?:\s*,\s*{CLOCK})*)",
            s.strip(),
        )
        for s in text.split("/")
    ]
    if all(parts):
        return [
            clock
            for item in parts
            if item[2] == WEEK[day.weekday()]
            and (not item[1] or int(item[1]) == day.day)
            for clock in re.findall(CLOCK, item[3])
        ]
    return None


def timing(ends, anchor):
    if ends is None:
        return [np.nan] * len(TIMING)
    delta = np.array([(pd.Timestamp(x) - anchor).total_seconds() / 60 for x in ends])
    # A show ending between adjacent hourly anchors contributes proportionally to each.
    return [
        float(np.maximum(0, 1 - abs(delta - center) / 60).sum())
        for center in (-60, 0, 60)
    ]


def build(data):
    from . import early_parking_shows as early

    seat = pd.read_csv(
        m.e.RAW / "parking_seat_offers.csv", dtype={"행사ID": str}
    ).set_index("행사ID")
    modern = pd.read_csv(
        m.e.INPUT / "공원_공식일정_2024_2025.csv.gz", dtype=str, keep_default_na=False
    )
    groups = {
        ds: g.to_dict("records")
        for ds, g in modern[modern.전날까지등록.eq("1")].groupby("날짜")
    }
    old = {
        r["evtSeq"]: r
        for path in (m.EARLY / "calendar").glob("*.json")
        for group in json.loads(path.read_text())
        for r in group
    }
    rules = defaultdict(list)
    for row in [
        *m.b.eb.read_csv(m.e.RAW / "park_notice_weekly_times.csv"),
        *m.b.eb.read_csv(m.e.RAW / "parking_nearby_weekly_times.csv"),
    ]:
        rules[row["행사ID"], row["확인한공지_시간원문"]].append(row)
    holidays = early.HOLIDAYS | set(
        pd.to_datetime(pd.read_csv(m.e.INPUT / "공휴일_2025.csv").날짜).dt.date
    )
    results, evidence = [], []
    for ds in sorted(set(data.train.index) | set(data.test.index)):
        day, meta = pd.Timestamp(ds).date(), data.meta.loc[ds]
        near = [r for r in groups.get(ds, []) if "KSPO DOME" not in r["장소"]]
        if day.year < 2024:
            near = [
                dict(
                    행사ID=str(k),
                    공연명=r["title"],
                    공지_시간원문=r["tm"] or "",
                    공지_소요시간=r["ndTm"] or "",
                    출처=f"https://www.ksponco.or.kr/olympicpark/eventInfo/eventInfoView.es?evtSeq={k}",
                )
                for k, r in old.items()
                if k != 4706
                and "02" not in r["plcItem"].split(",")
                and r["regDate"][:10] < ds
                and r["beginDt"] <= ds <= r["endDt"]
                and early.has_performance(r, day)
            ]
        if len(near) != meta.주변행사수:
            raise ValueError(f"{ds} 주변 일정 수 불일치")
        ends, unknown = [], 0
        for r in near:
            clocks, duration = (
                starts(r, day, rules, holidays),
                m.b.duration(r["공지_소요시간"]),
            )
            known = clocks is not None and (not clocks or duration is not None)
            stamps = (
                [
                    pd.Timestamp(f"{ds} {t}") + pd.Timedelta(minutes=duration)
                    for t in clocks
                ]
                if known
                else []
            )
            ends.extend(stamps)
            unknown += int(not known)
            evidence.append(
                dict(
                    공연일=ds,
                    주변공연=r["공연명"],
                    행사ID=r["행사ID"],
                    공지시각=r["공지_시간원문"],
                    공지소요=r["공지_소요시간"],
                    예정종료_KST="|".join(str(t)[:16] for t in stamps),
                    판정=("예정 종료 확인" if stamps else "당일 회차 없음")
                    if known
                    else "미확인",
                    출처=r["출처"],
                )
            )
        event_id = re.search(r"evtSeq=(\d+)", meta.출처)[1]
        offer = (
            seat.loc[event_id]
            if event_id in seat.index and seat.at[event_id, "공개일"] < ds
            else {}
        )
        anchor = pd.Timestamp(meta.종료)
        results.append(
            dict(
                공연일=ds,
                투어ID=meta.투어ID,
                가수ID=meta.가수ID,
                예정종료_KST=str(anchor)[:16],
                **{
                    SEAT: offer.get(SEAT),
                    "좌석근거": offer.get("산정근거"),
                    "좌석출처": offer.get("출처"),
                },
                주변행사수=len(near),
                주변종료미확인수=unknown,
                주변예정종료_KST="|".join(str(t)[:16] for t in ends),
                **dict(zip(TIMING, timing(None if unknown else ends, anchor))),
            )
        )
    OUT.mkdir(exist_ok=True)
    for records, file in [
        (results, "공연전_입력.csv"),
        (evidence, "주변종료_근거.csv"),
    ]:
        pd.DataFrame(records).to_csv(OUT / file, index=False, encoding="utf-8-sig")


BASE = "61회 조합"
SEATS_ONLY = "좌석 규모 추가"
CLOCKS_ONLY = "주변 예정 종료 추가"
BOTH = "좌석·주변 종료 추가"


def reweight(weights, frame, target, columns, scale):
    """Retain missing records' original mass. Redistribute only comparable records."""
    t = target[columns].to_numpy(dtype=float)
    x = frame[columns].to_numpy(dtype=float)
    valid = np.isfinite(x).all(axis=1)
    if not np.isfinite(t).all() or valid.sum() < 2:
        return weights
    distance = np.abs(x[valid] - t).sum(axis=1) / scale
    local = weights[valid] * np.exp2(-np.minimum(distance, 40))
    out = weights.copy()
    out[valid] = local * (weights[valid].sum() / local.sum())
    return out


def archived_context():
    return pd.read_csv(OUT / "공연전_입력.csv", index_col="공연일")


def context_for_show(archive, day, target, end):
    """An explicit empty list means the operator verified there are no neighboring sessions."""
    row = archive.loc[day] if day in archive.index else None
    matched = (
        row is not None and row.가수ID == target.가수ID and row.투어ID == target.투어ID
    )
    seats = target.get(SEAT, row[SEAT] if matched else None)
    if (
        seats is not None
        and not pd.isna(seats)
        and (not np.isfinite(float(seats)) or float(seats) <= 0)
    ):
        raise ValueError("회당규모_석은 양수여야 합니다.")
    dates = None
    if "주변예정종료_KST" in target:
        dates = target["주변예정종료_KST"]
        if dates is not None and (
            not isinstance(dates, list)
            or any(
                not isinstance(x, str)
                or not re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d", x)
                or not -1 <= (pd.Timestamp(x).normalize() - pd.Timestamp(day)).days <= 1
                for x in dates
            )
        ):
            raise ValueError(
                "주변예정종료_KST는 확인된 공연별 YYYY-MM-DD HH:MM 목록입니다."
            )
    elif matched and not row.주변종료미확인수 and row.주변행사수 == target.주변행사수:
        dates = (
            str(row.주변예정종료_KST).split("|")
            if pd.notna(row.주변예정종료_KST)
            else []
        )
    elif target.주변행사수 == 0:
        dates = []
    if dates and target.주변행사수 == 0:
        raise ValueError("주변행사수 0과 주변 예정 종료가 일치하지 않습니다.")
    features = pd.Series(
        [np.nan if seats is None else float(seats), *timing(dates, end)],
        index=[SEAT, *TIMING],
    )
    features.attrs["주변예정종료_KST"] = dates
    return features


def forecasts(data, archive, day, target, normal, context):
    cutoff = min(pd.Timestamp(day), m.b.CUT)
    related, _ = data.matches(data.train, target)
    pool = data.train[~related & data.available.lt(cutoff)]
    if pool.empty:
        raise m.InsufficientHistory("참조할 다른 가수의 이전 출차 자료가 없습니다.")
    weights = m.weights(pool, target)
    residual = data.curves.loc[pool.index].to_numpy() - np.stack(
        [data.background(date) for date in pool.index]
    )
    try:
        pred, audit = data.predict(day, target, normal)
        base_curve = pred[m.ARTIST_CURVE]
        branch = m.ARTIST_CURVE
    except m.InsufficientHistory:
        base_curve = np.maximum(0, normal + weights @ residual)
        branch = "다른 가수 유사 공연"
        audit = {"학습일": "|".join(pool.index), "종료근거일": "", "직접참조일": ""}
    features = archive.loc[pool.index]
    # Half weight at a 3,000-seat difference or one shifted concurrent show;
    # keep the original group-balancing and 3-hour units of the background-adjusted curves.
    seats = reweight(weights, features, context, [SEAT], 3000)
    near = reweight(weights, features, context, TIMING, 1)
    together = reweight(seats, features, context, TIMING, 1)
    curves = {BASE: base_curve}
    for name, w in [(SEATS_ONLY, seats), (CLOCKS_ONLY, near), (BOTH, together)]:
        curves[name] = np.maximum(0, base_curve + (w - weights) @ residual)
    audit.update(
        기본분기=branch,
        추가변수_참조일="|".join(pool.index),
        좌석확인_참조수=int(features[SEAT].notna().sum()),
        주변종료확인_참조수=int(features[TIMING[0]].notna().sum()),
    )
    return curves, audit


def exclude(data, target):
    hidden = copy(data)
    related, _ = data.matches(data.train, target)
    hidden.train = data.train.loc[~related]
    hidden.available = data.available.loc[hidden.train.index]
    hidden.curves = data.curves.loc[hidden.train.index]
    related, _ = data.matches(data.end_records, target)
    hidden.end_records = data.end_records.loc[~related]
    return hidden


def add_2019_history(data, archive, months):
    directory = m.e.INPUT / "2019년_차량추가"
    features = pd.read_csv(directory / "추가_공연별학습입력.csv", index_col="공연일")
    dates = pd.to_datetime(features.index)
    if not set(dates.year) == {2019} or not set(months) <= {7, 10, 11}:
        raise ValueError("2019년 수록 월 검토 필요")
    features = features.loc[dates.month.isin(months), data.train.columns]
    meta = pd.read_csv(directory / "공연일정_학습판정.csv", index_col="공연일").loc[
        features.index
    ]
    if features.empty or not meta.판정.eq("학습").all():
        raise ValueError("검증된 학습 회차 필요")
    data.add_training_rows(directory, features, meta)
    traffic = pd.read_csv(
        directory / "차량_5분_2019.csv.gz", index_col=0, parse_dates=True
    )
    traffic = traffic.loc[traffic.index.month.isin(months), data.traffic.columns]
    data.traffic = pd.concat(
        [data.traffic, traffic], verify_integrity=True
    ).sort_index()
    new = pd.read_csv(directory / "공연전_입력.csv", index_col="공연일").loc[
        features.index
    ]
    return pd.concat([archive, new], verify_integrity=True).sort_index()
