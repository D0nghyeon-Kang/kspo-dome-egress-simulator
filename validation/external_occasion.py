"""Replay both frozen parking models on independently sourced concert-end records."""

import pandas as pd

from . import parking_occasion as model

ROOT = model.base.paired.ROOT
EARLY = ROOT / "2022_2023_차량추가"
OUT = ROOT / "연말기념_신규공연검증"
DIRECT = "종료 시각 명시"
DERIVED = "소요시간 환산"
NO_SCHEDULE = "예정 소요시간 미확인"
STEP = pd.Timedelta(minutes=5)
WINDOW = pd.Timedelta(hours=3)


def observed_peak(raw, end):
    """Use only whole measured bins within the three hours following the last song."""
    start, stop = end.ceil(STEP), (end + WINDOW).floor(STEP)
    days = pd.date_range(
        end.normalize() - pd.Timedelta(days=1), (stop - STEP).normalize()
    )
    for day in days:
        bins = raw.reindex(pd.date_range(day, periods=288, freq=STEP))
        if not bins.입차기준일수록.eq(True).all() or bins.출차.isna().any():
            raise ValueError(f"출차 원표 수록 불완전 {day.date()}")
    counts = raw.loc[start : stop - STEP, "출차"]
    if counts.min() < 0 or counts.max() <= 0:
        raise ValueError(f"출차 피크 관측 불가 {end}")
    peak_times = counts.index[counts.eq(counts.max())]
    # Also replay the previous report's grid for off-grid end clocks.
    prior_grid = model.base.model.e.observed_window(raw, end)
    aligned, _ = model.base.paired.first_peak(end, prior_grid)
    return {
        "관측피크_KST": peak_times[0],
        "공동피크_KST": "|".join(peak_times.strftime("%Y-%m-%d %H:%M")),
        "최대5분출차_대": int(counts.max()),
        "전체관측구간수": len(counts),
        "종료정렬_비례배분피크_KST": aligned,
    }


def preshow(row, meta):
    start = pd.Timestamp(row.시작)
    if (
        start.date().isoformat() != row.name
        or row.사전확인가능일 >= row.name
        or row.KOPIS_ID != meta.KOPIS_ID
        or (pd.notna(meta.가수ID) and row.가수ID != meta.가수ID)
        or (pd.notna(meta.투어ID) and row.투어ID != meta.투어ID)
        or (pd.notna(meta.시작) and start != pd.Timestamp(meta.시작))
    ):
        raise ValueError(f"공지와 공원의 회차 정보 불일치 {row.name}")
    flags = model.occasion(
        row.공연명,
        start,
        pd.Timestamp(row.서울첫시작),
        pd.Timestamp(row.서울마지막시작),
        bool(row.기념공지),
        bool(row.투어피날레공지),
    )
    flags["연말공지"] |= bool(row.연말공지)
    scheduled = start + pd.to_timedelta(row.공지소요_분, unit="min")
    if pd.notna(meta.종료) and scheduled != pd.Timestamp(meta.종료):
        raise ValueError(f"사전 공지 종료 불일치 {row.name}")
    alias = f"KSPO-{int(meta.공연ID)}" if pd.notna(meta.공연ID) else row.투어ID
    return dict(
        가수ID=row.가수ID,
        투어ID=row.투어ID,
        행사별칭=alias,
        예정종료_KST=scheduled,
        예정종료_시=scheduled.hour + scheduled.minute / 60,
        러닝타임=row.공지소요_분,
        유형표시=model.base.kind(row.공연명),
        주변행사수=int(meta.주변행사수),
        **flags,
    )


def read_cases():
    cases = pd.read_csv(
        model.RAW / "external_occasion_sessions.csv", index_col="공연일"
    )
    meta = pd.concat(
        pd.read_csv(f, index_col="공연일")
        for f in (EARLY / "공연일정_학습판정.csv", ROOT / "전체공연_학습판정.csv")
    )
    traffic = pd.concat(
        pd.read_csv(
            f,
            usecols=["시각_KST", "출차", "입차기준일수록"],
            index_col="시각_KST",
            parse_dates=True,
        )
        for f in (
            EARLY / "차량_5분_2022_2023.csv.gz",
            ROOT / "차량_5분_2024_2025.csv.gz",
        )
    )
    if not (
        cases.index.is_unique
        and meta.index.is_unique
        and traffic.index.is_unique
        and traffic.index.is_monotonic_increasing
    ):
        raise ValueError("날짜 또는 차량 원표 식별자 확인 필요")
    targets, scores = {}, {}
    for day, row in cases.iterrows():
        target = preshow(row, meta.loc[day])
        if row.근거종류 == DERIVED:
            actual = pd.Timestamp(row.시작) + pd.Timedelta(minutes=row.현장소요근사_분)
        else:
            actual = pd.Timestamp(row.종료시각기록_KST)
        if pd.isna(actual) or actual <= pd.Timestamp(row.시작):
            raise ValueError(f"종료 근거의 날짜·시각 확인 필요 {day}")
        scheduled = target["예정종료_KST"]
        scores[day] = dict(
            가수=row.가수,
            확인또는환산종료_KST=actual,
            예정종료_KST=scheduled,
            종료지연_분=(actual - scheduled) / model.base.MINUTE,
            판정=NO_SCHEDULE if pd.isna(scheduled) else row.근거종류,
            종료출처URL=row.종료출처URL,
            **observed_peak(traffic, actual),
        )
        if pd.notna(scheduled):
            targets[day] = target
    return (
        pd.DataFrame.from_dict(scores, orient="index").rename_axis("공연일"),
        pd.DataFrame.from_dict(targets, orient="index").rename_axis("공연일"),
    )


def compare():
    scores, targets = read_cases()
    _, _, original, evidence, _ = model.load()
    if not scores.index.intersection(original.index.union(evidence.index)).empty:
        raise ValueError("신규 검증일이 기존 모델 학습자료에 포함됨")
    rows = model.evaluate(scores, targets, original, evidence)
    rows = rows.loc[rows.방법.isin([model.BASE, model.FULL])].join(
        scores[["판정", "종료정렬_비례배분피크_KST"]], on="공연일"
    )
    rows["종료정렬피크오차_분"] = (
        rows.예측피크_KST - rows.종료정렬_비례배분피크_KST
    ) / model.base.MINUTE
    sums = []
    for label, g in rows.groupby("판정", sort=False):
        summary = model.summarize(g).assign(판정=label, 가수수=g.가수.nunique())
        alternate = g.groupby(["검증", "방법"]).종료정렬피크오차_분.agg(
            lambda e: e.abs().mean()
        )
        sums.append(
            summary.join(
                alternate.rename("종료정렬피크_평균절대오차_분"), on=["검증", "방법"]
            )
        )
    # Check whether transfer to new artists depends on the two motivating artists.
    excluded = {"성시경", "girlsgeneration"}
    strict_targets = targets.loc[scores.index[scores.판정.eq(DIRECT)]]
    ablated = model.evaluate(
        scores,
        strict_targets,
        original[~original.가수ID.isin(excluded)],
        evidence[~evidence.가수ID.isin(excluded)],
    )
    dependence = model.summarize(ablated[ablated.방법.isin([model.BASE, model.FULL])])
    return scores, rows, pd.concat(sums, ignore_index=True), dependence


def main():
    scores, rows, summary, dependence = compare()
    OUT.mkdir(exist_ok=True)
    for stem, frame in (
        ("종료근거와_관측피크", scores.reset_index()),
        ("회차별_예측과오차", rows),
        ("검증요약", summary),
        ("성시경_소녀시대_학습제외", dependence),
    ):
        frame.to_csv(OUT / f"{stem}.csv", index=False, encoding="utf-8-sig")
    print(summary.round(2).to_string(index=False))


if __name__ == "__main__":
    main()
