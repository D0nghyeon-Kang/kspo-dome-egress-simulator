"""Predict the end of a show and the subsequent parking peak from advance notices."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from . import parking_end_peak as paired, select_encore as model

OUT = paired.ROOT / "종료와_출차간격_분리학습"
GROUP = "가수·투어 제외 교차검증"
PAST = "공개일 기준 순차검증"
FEATURES = [
    "가수ID",
    "투어ID",
    "행사별칭",
    "러닝타임",
    "유형표시",
    "예정종료_시",
    "주변행사수",
]
# Conservative usable dates, KST. February and April files were registered
# Aug 18. October was registered July 2 of the following year. November and
# December use the date of the verified archive where metadata is ambiguous.
TRAFFIC_AVAILABLE = {
    "2025-02": "2025-08-19",
    "2025-04": "2025-08-19",
    "2025-10": "2026-07-03",
    "2025-11": "2026-11-29",
    "2025-12": "2026-11-29",
}
METHODS = {
    "기존 모델": "기존예측피크_KST",
    "예정 종료 +20분": "예정종료20_KST",
    "예측 종료 +20분": "예측종료20_KST",
    "두 단계 학습": "두단계피크_KST",
    "실제 종료 +20분 (사후 참고)": "실제종료20_KST",
}
MINUTE = pd.Timedelta(minutes=1)


def kind(title):
    return model.show_kind(title.replace("-", " "))


def load_data():
    meta = pd.read_csv(paired.ROOT / "전체공연_학습판정.csv", index_col="공연일")
    archive = pd.read_csv(
        paired.ROOT / "61회_기본모델/공연전_입력.csv", index_col="공연일"
    )
    scores = pd.read_csv(paired.OUT / "공연별_오차분해.csv")
    scores = scores[
        (scores.근거구분 == paired.DIRECT) & (scores.관측창 == paired.POST)
    ].set_index("공연일")
    clock_sources = model.sources(meta)
    recent = meta.loc[
        scores.index, ["가수ID", "투어ID", "공연ID", "시작", "공연명"]
    ].copy()
    if (
        not recent.index.is_unique
        or not recent.투어ID.equals(scores.투어ID)
        or not recent.가수ID.equals(archive.loc[recent.index, "가수ID"])
    ):
        raise ValueError("일정과 관측의 가수·투어 연결 확인 필요")
    end = pd.to_datetime(archive.loc[recent.index, "예정종료_KST"])
    if not end.equals(pd.to_datetime(scores.예정종료_KST)):
        raise ValueError("저장된 공지 종료 시각 불일치")
    recent["행사별칭"] = "KSPO-" + recent.공연ID.astype(str)
    recent["러닝타임"] = (end - pd.to_datetime(recent.시작)) / MINUTE
    recent["유형표시"] = recent.공연명.map(kind)
    recent["예정종료_시"] = end.dt.hour + end.dt.minute / 60
    recent["예정종료_KST"] = end
    recent["주변행사수"] = archive.loc[recent.index, "주변행사수"]
    recent["지연_분"] = scores.종료지연_분
    recent["종료후간격_분"] = scores.관측_확인종료후간격_분
    # December audience clocks lack timestamped revisions in the archive.
    recent["종료가용일"] = clock_sources.사용가능일.reindex(recent.index)
    december = recent.index.str.startswith("2025-12")
    recent.loc[december, "종료가용일"] = "2026-11-29"
    traffic_dates = recent.index.str[:7].map(TRAFFIC_AVAILABLE)
    if recent.종료가용일.isna().any() or traffic_dates.isna().any():
        raise ValueError("관측 기록의 사용 가능일 확인 필요")
    recent["간격가용일"] = [max(a, b) for a, b in zip(recent.종료가용일, traffic_dates)]

    # These three clock observations have no matching vehicle counts.
    early = clock_sources.loc[
        (clock_sources.index < "2025")
        & clock_sources.근거형태.eq("세트리스트 종료시각")
    ].copy()
    early["행사별칭"] = early.투어ID
    early = early.rename(
        columns={"공지대비지연_분": "지연_분", "사용가능일": "종료가용일"}
    )
    training = pd.concat([early, recent], verify_integrity=True).sort_index()
    return scores, recent[[*FEATURES, "예정종료_KST"]], training


def training_rows(history, target, stage, cutoff):
    ids = {target.투어ID, target.행사별칭}
    keep = (
        history.가수ID.ne(target.가수ID)
        & ~history.투어ID.isin(ids)
        & ~history.행사별칭.isin(ids)
        & history[stage + "가용일"].notna()
    )
    if cutoff is not None:
        keep &= (history.index < cutoff) & history[stage + "가용일"].le(cutoff)
    return history.loc[keep]


def artist_weights(rows, distance):
    repeats = rows.groupby("가수ID").가수ID.transform("size")
    weights = np.exp2(-distance) / repeats
    return weights / weights.sum()


def five(minutes):
    return int(np.floor(minutes / 5 + 0.5)) * 5


def end_weights(end_ref, duration, show_kind):
    distance = abs(end_ref.러닝타임 - duration) / 30
    if show_kind is not None:
        distance = distance + 0.5 * end_ref.유형표시.ne(show_kind)
    return artist_weights(end_ref, distance)


def end_delay(end_ref, duration, show_kind):
    if end_ref.empty:
        return 0
    weights = end_weights(end_ref, duration, show_kind)
    delays = end_ref.지연_분.sort_values(kind="stable")
    return five(delays.iloc[np.searchsorted(weights.loc[delays.index].cumsum(), 0.5)])


def predict(history, target, scheduled, cutoff):
    """Cutoff is the forecast date in KST; None is for retrospective folds only."""
    end_ref = training_rows(history, target, "종료", cutoff)
    lag_ref = training_rows(history, target, "간격", cutoff)
    delay = end_delay(end_ref, target.러닝타임, target.유형표시)
    if lag_ref.empty:
        lag = 20
    else:
        clock_diff = abs(lag_ref.예정종료_시 - target.예정종료_시)
        distance = (
            np.minimum(clock_diff, 24 - clock_diff) / 1.5
            + abs(lag_ref.주변행사수 - target.주변행사수) / 2
        )
        weights = artist_weights(lag_ref, distance)
        lag = five(weights @ lag_ref.종료후간격_분)
    end = scheduled + delay * MINUTE
    return {
        "예정종료_KST": scheduled,
        "예측종료_KST": end,
        "예측지연_분": delay,
        "예측간격_분": lag,
        "두단계피크_KST": end + lag * MINUTE,
        "예측종료20_KST": end + 20 * MINUTE,
        "예정종료20_KST": scheduled + 20 * MINUTE,
        "종료학습수": len(end_ref),
        "간격학습수": len(lag_ref),
        "종료학습일": "|".join(end_ref.index),
        "간격학습일": "|".join(lag_ref.index),
    }


def evaluate(scores, targets, history):
    results = []
    for day, target in targets.iterrows():
        truth = scores.loc[day]
        scheduled = target.예정종료_KST
        actual, peak = (
            pd.Timestamp(truth.확인또는환산종료_KST),
            pd.Timestamp(truth.관측피크_KST),
        )
        for split, cutoff in [(GROUP, None), (PAST, day)]:
            pred = predict(history, target, scheduled, cutoff)
            row = dict(
                검증=split,
                공연일=day,
                가수=truth.가수,
                투어ID=target.투어ID,
                **pred,
                실제종료_KST=actual,
                실측피크_KST=peak,
                실제종료20_KST=actual + 20 * MINUTE,
                기존예측피크_KST=pd.Timestamp(truth.기존예측피크_KST),
                종료출처=truth.종료출처URL,
            )
            row["종료오차_분"] = int((pred["예측종료_KST"] - actual) / MINUTE)
            row["실측간격_분"] = int((peak - actual) / MINUTE)
            row["간격오차_분"] = pred["예측간격_분"] - row["실측간격_분"]
            for name, col in METHODS.items():
                row[name + "_오차분"] = int((row[col] - peak) / MINUTE)
            if row["두 단계 학습_오차분"] != row["종료오차_분"] + row["간격오차_분"]:
                raise ValueError("종료 오차와 간격 오차의 합 불일치")
            for base in ("기존 모델", "예측 종료 +20분"):
                row[base + "_대비절대오차감소_분"] = abs(row[base + "_오차분"]) - abs(
                    row["두 단계 학습_오차분"]
                )
            results.append(row)
    return pd.DataFrame(results)


def summarize(results):
    rows = []
    for split, group in results.groupby("검증", sort=False):
        for name in METHODS:
            err = group[name + "_오차분"]
            gains = err.abs() - group["두 단계 학습_오차분"].abs()
            rows.append(
                dict(
                    검증=split,
                    방법=name,
                    공연수=len(group),
                    피크평균절대오차_분=err.abs().mean(),
                    가수균등_절대오차_분=err.abs().groupby(group.가수).mean().mean(),
                    두단계모델_오차감소_분=gains.mean(),
                    두단계개선=int((gains > 0).sum()),
                    동일=int((gains == 0).sum()),
                    두단계악화=int((gains < 0).sum()),
                )
            )
    return pd.DataFrame(rows)


def predict_show(show, history, as_of=None):
    start = pd.Timestamp(f"{show['공연일']} {show['시작_KST']}")
    duration, nearby = float(show["러닝타임"]), float(show["주변행사수"])
    if not (0 < duration < 1440 and nearby >= 0 and nearby.is_integer()):
        raise ValueError("예정 러닝타임 또는 주변행사수 확인 필요")
    scheduled = start + duration * MINUTE
    if scheduled.second or scheduled.microsecond or scheduled.minute % 5:
        raise ValueError("예정 종료는 5분 단위로 입력하세요.")
    artist = model.b.u.artist_id(show["가수ID"])
    tour = show["투어ID"]
    if not artist or not isinstance(tour, str) or not tour.strip():
        raise ValueError("가수와 투어 ID 확인 필요")
    tour = tour.strip()
    target = pd.Series(
        dict(
            가수ID=artist,
            투어ID=tour,
            행사별칭=show.get("행사별칭", tour),
            러닝타임=duration,
            유형표시=kind(show["공연명"]),
            예정종료_시=scheduled.hour + scheduled.minute / 60,
            주변행사수=nearby,
        )
    )
    # An archived notice can be replayed as of an earlier day. Upcoming shows
    # may only use records already available at the time of the forecast.
    today = pd.Timestamp.now(tz="Asia/Seoul").date()
    cutoff = min(today, start.date(), pd.Timestamp(as_of).date() if as_of else today)
    return predict(history, target, scheduled, cutoff.isoformat())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--show", type=Path, help="새 공연의 사전 일정 JSON")
    parser.add_argument("--as-of", help="예측 당시 날짜 YYYY-MM-DD (KST)")
    args = parser.parse_args()
    if args.as_of and not args.show:
        parser.error("--as-of에는 --show가 필요합니다.")
    scores, targets, history = load_data()
    if args.show:
        pred = predict_show(
            json.loads(args.show.read_text(encoding="utf-8-sig")), history, args.as_of
        )
        print(json.dumps(pred, default=str, ensure_ascii=False, indent=2))
        return
    rows = evaluate(scores, targets, history)
    summary = summarize(rows)
    OUT.mkdir(exist_ok=True)
    for name, frame in [
        ("공연별_비교", rows),
        ("평균오차", summary),
        (
            "학습관측",
            history.reset_index()[
                [
                    "공연일",
                    *FEATURES,
                    "지연_분",
                    "종료가용일",
                    "종료후간격_분",
                    "간격가용일",
                ]
            ],
        ),
    ]:
        frame.to_csv(OUT / f"{name}.csv", index=False, encoding="utf-8-sig")
    print(summary.round(2).to_string(index=False))


if __name__ == "__main__":
    main()
