"""공연일 5분 주차표 생성 및 투어 단위 검증. 실행 방법은 같은 폴더의 결과 보고서 참조."""

from __future__ import annotations

import argparse
import math
import unicodedata
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from statistics import mean

import numpy as np

if __package__:
    from . import (
        parking_event_bins as eb,
        parking_forecast as pf,
        parking_notices as notices,
    )
else:
    import parking_event_bins as eb
    import parking_forecast as pf
    import parking_notices as notices

OUT = eb.ROOT / "data/processed/parking/event_curves_2025"
SPLIT = date(2025, 7, 1)
FORWARD = "상반기 학습·하반기 검증"
LOTO = "투어 하나씩 제외"
RAW = "기존 +60분"
BACKGROUND = "기존 +60분과 평시 출차"
SIMILAR = "유사 공연 곡선과 평시 출차"
HYBRID = "+60분 피크·유사 공연 총량"
HYBRID_PARK = "+60분 피크·유사 공연 총량(평시 평균 포함)"
PROJECTED = "+60분 공동 피크·유사 곡선 최소 조정"
OVERLAP = "종료 중첩으로 고른 유사 공연"
PROJECTED_OVERLAP = "+60분 공동 피크·종료 중첩 유사 곡선 최소 조정"
WEATHER = "공연 전 관측 기온 추가 (회고 실험)"
ADVANCE = "시작 전 입차 없이 피크 주변 최소 조정"
EXTRA = "날짜별 공지로 복원한 추가 투어"
METHODS = (
    RAW,
    BACKGROUND,
    SIMILAR,
    HYBRID,
    HYBRID_PARK,
    PROJECTED,
    OVERLAP,
    PROJECTED_OVERLAP,
    ADVANCE,
    WEATHER,
)
METRICS = ["첫피크절대오차_분", "5분출차_MAE_대", "3시간총량절대오차_대"]


@dataclass
class Case:
    event: eb.CalendarDay
    end: datetime
    intake: int | None
    normal_in: float | None
    normal_out: np.ndarray
    observed: np.ndarray | None
    shifted: np.ndarray | None = None
    overlap: int | None = None
    temperature: float | None = None


def reference_days(event, candidates, parking, src, pre, end, park_days):
    """최근 최대 8일, 같은 요일/주말 여부를 우선. 대상 공연일보다 앞선 온전한 비공연일만."""
    usable = []
    for d in candidates:
        if d >= event.day:
            continue
        offset = d - event.day
        if parking.status(src, (d - eb.YEAR).days) != "수록":
            continue
        if pre and parking.window(src, pre + offset, 24, 0) is None:
            continue
        if end:
            last = (end + offset + timedelta(minutes=175)).date()
            if (
                last >= event.day
                or (last != d and last in park_days)
                or parking.window(src, end + offset, 36, 1) is None
            ):
                continue
        usable.append(d)
    same = [d for d in usable if d.weekday() == event.day.weekday()]
    kind = [d for d in usable if (d.weekday() >= 5) == (event.day.weekday() >= 5)]
    for label, days in [("같은 요일", same), ("평일·주말 구분", kind)]:
        if len(days) >= 3:
            return label, sorted(days)[-8:]
    return "요일 혼합", sorted(usable)[-8:]


def make_cases(events, parking, controls, park_days):
    cases, catalog = [], []
    for event in events:
        day = event.day
        src = parking.source(day)
        quality = parking.status(src, (day - eb.YEAR).days)
        start = eb.at(day, event.first_start) if event.first_start else None
        pre = start - timedelta(hours=2) if start else None
        end = eb.at(day, event.end) if event.end else None
        if end and event.last_start and end < eb.at(day, event.last_start):
            end += timedelta(days=1)
        intake = parking.window(src, pre, 24, 0) if pre else None
        observed = parking.window(src, end, 36, 1) if end else None
        row = {
            "공연일": day,
            "공연명": event.title,
            "투어ID": event.tour,
            "일정출처": event.sources,
            "첫_시작_KST": event.first_start,
            "KOPIS_예정종료_KST": event.end,
            "전날공지_주변행사수": event.nearby,
            "입출차원본": eb.NAMES[src] if quality != "미확인" else "",
            "당일자료상태": quality,
            "첫시작전2시간_입차_대": int(intake.sum()) if intake is not None else "",
            "평시2시간_입차_대": "",
            "초과입차_대": "",
            "평시비교방식": "",
            "평시참조일": "",
            "예정종료후3시간_출차_대": int(observed.sum())
            if observed is not None
            else "",
            "비교판정": event.reason or "포함",
        }
        label, dates = reference_days(
            event, controls, parking, src, pre, end, park_days
        )
        if dates and quality == "수록":
            offsets = [d - day for d in dates]
            row.update(
                {
                    "평시비교방식": label,
                    "평시참조일": "|".join(d.isoformat() for d in dates),
                }
            )
            if intake is not None:
                normal_in = mean(
                    float(parking.window(src, pre + off, 24, 0).sum())
                    for off in offsets
                )
                row.update(
                    {
                        "평시2시간_입차_대": round(normal_in, 2),
                        "초과입차_대": round(intake.sum() - normal_in, 2),
                    }
                )
            if not event.reason:
                if intake is None or observed is None:
                    row["비교판정"] = "입차 또는 종료 후 3시간 범위 불완전"
                else:
                    normal_out = np.mean(
                        [parking.window(src, end + off, 36, 1) for off in offsets],
                        axis=0,
                    )
                    cases.append(
                        Case(
                            event,
                            end,
                            int(intake.sum()),
                            normal_in,
                            normal_out,
                            observed,
                        )
                    )
        elif not event.reason:
            row["비교판정"] = "참조일 부족 또는 자료범위 불완전"
        catalog.append(row)
    return cases, catalog


def add_temperature(cases, rows):
    # 공연 시작 전 마지막 시간 관측. 발표시각이 없는 사후 자료이므로 별도 민감도 실험에만 사용.
    hourly = {}
    for row in rows:
        if row["기온"].strip():
            stamp = datetime.fromisoformat(row["ISSUED_DATE"])
            value = float(row["기온"])
            if stamp in hourly or not math.isfinite(value):
                raise ValueError(f"기온의 중복 또는 비유한값 {stamp}")
            hourly[stamp] = value, row["COLLECTED_DATE"]
    audit = []
    for c in cases:
        start = eb.at(c.event.day, c.event.first_start)
        stamp = (start - timedelta(microseconds=1)).replace(
            minute=0, second=0, microsecond=0
        )
        observation = hourly.get(stamp)
        c.temperature = observation[0] if observation else None
        audit.append(
            {
                "공연일": c.event.day,
                "공식시작_KST": start,
                "직전정시_KST": stamp,
                "기온_C": c.temperature if observation else "",
                "자료수집일시": observation[1] if observation else "",
                "공연전_게시확인": "미확인",
            }
        )
    return audit


def distance(a, b, use_overlap=False, use_intake=True, use_weather=False):
    # 1시간 종료 차이, 주말 여부, 주변 행사 1개, 평시 대비 유입 배율 2배 차이에 각각 1점.
    def log_intake(c):
        return math.log2((c.intake + 1) / (c.normal_in + 1))

    clock_a = a.end.hour * 60 + a.end.minute
    clock_b = b.end.hour * 60 + b.end.minute
    diff = abs(clock_a - clock_b)
    nearby_gap = abs(a.event.nearby - b.event.nearby)
    if use_overlap and a.overlap is not None and b.overlap is not None:
        nearby_gap = abs(a.overlap - b.overlap)
    temp_gap = (
        abs(a.temperature - b.temperature) / 10
        if use_weather and a.temperature is not None and b.temperature is not None
        else 0
    )
    return (
        temp_gap
        + min(diff, 1440 - diff) / 60
        + int((a.event.day.weekday() >= 5) != (b.event.day.weekday() >= 5))
        + nearby_gap
        + (abs(log_intake(a) - log_intake(b)) if use_intake else 0)
    )


def analog(target, train, use_overlap=False, use_intake=True, use_weather=False):
    """서로 다른 투어의 가까운 3회차. 관측값은 이웃 선택이 끝난 뒤에만 사용."""
    ordered = sorted(
        (c for c in train if c.event.tour != target.event.tour),
        key=lambda c: (
            distance(target, c, use_overlap, use_intake, use_weather),
            c.event.day,
        ),
    )
    selected, tours = [], set()
    for c in ordered:
        if c.event.tour not in tours:
            tours.add(c.event.tour)
            selected.append(c)
        if len(selected) == 3:
            break
    if not selected:
        raise ValueError("다른 투어의 학습 회차가 없습니다.")
    residual = np.mean([c.observed - c.normal_out for c in selected], axis=0)
    return np.maximum(0, target.normal_out + residual), selected


def scale_to_total(shape, total):
    """5분 구간의 비율을 유지해 주어진 창의 예측 합계에 맞춘다."""
    shape = np.asarray(shape, dtype=float)
    if (
        not np.isfinite(total)
        or total < 0
        or not np.isfinite(shape).all()
        or (shape < 0).any()
    ):
        raise ValueError("출차 예측은 유한한 0 이상의 대수여야 합니다.")
    if total == 0:
        return np.zeros_like(shape)
    mass = shape.sum()
    if mass == 0:
        raise ValueError(
            "출차량이 0인 기준 곡선에는 피크가 없어 양의 총량을 배분할 수 없습니다."
        )
    return shape * (total / mass)


def project_peak(similar, fixed):
    """유사 곡선과 제곱 차이를 최소화하면서 고정 피크 구간을 같은 높이로 묶는다."""
    similar = np.asarray(similar, dtype=float)
    fixed = np.asarray(fixed, dtype=float)
    if similar.ndim != 1 or not similar.size or similar.shape != fixed.shape:
        raise ValueError("서로 같은 길이의 5분 곡선이 필요합니다.")
    if (
        not (np.isfinite(similar).all() and np.isfinite(fixed).all())
        or min(similar.min(), fixed.min()) < 0
    ):
        raise ValueError("음수 또는 비유한 출차 대수")
    if similar.sum() == 0:
        return similar.copy()
    if fixed.max() == 0:
        raise ValueError("기준 피크를 정할 수 없습니다.")
    peak = fixed.max() - fixed <= 1e-7
    # 원본 집계의 해상도인 1대만큼 피크 밖 상한을 낮춘다. 미소 총량에서는 비음수를 우선한다.
    margin = min(1.0, similar.sum() / (2 * len(similar)))
    count = int(peak.sum())
    pooled = similar[peak].sum()
    for other in sorted(similar[~peak] + margin, reverse=True):
        if other <= pooled / count:
            break
        pooled += other
        count += 1
    height = pooled / count
    return np.where(peak, height, np.minimum(similar, height - margin))


def peaks(values):
    highest = float(max(values))
    if highest <= 0:
        return []
    # 웹 엔진과 같은 동률 허용오차. 시각 묶기는 parking_forecast와 공유.
    return pf.observed_ranges([int(abs(float(v) - highest) <= 1e-7) for v in values])


def near_peaks(values):
    values = np.asarray(values)
    if values.max() <= 0:
        return []
    return pf.observed_ranges((values >= values.max() * 0.95).astype(int))


def score(c, forecast):
    return score_arrays(c.end, c.observed, forecast)


def score_arrays(end, actual, forecast):
    pred_spans, obs_spans = peaks(forecast), peaks(actual)
    signed, nearest = pf.differences(pred_spans, obs_spans)
    return {
        "관측피크_KST": pf.bands(end, obs_spans),
        "예측최대의95%이상_KST": pf.bands(end, near_peaks(forecast)),
        "95%이상_총분": sum(right - left for left, right in near_peaks(forecast)),
        "예측피크_KST": pf.bands(end, pred_spans),
        "첫피크예측빼기관측_분": signed,
        METRICS[0]: abs(signed) if signed is not None else None,
        "공동피크최소시차_분": nearest,
        METRICS[1]: float(np.abs(forecast - actual).mean()),
        "관측3시간_대": int(actual.sum()),
        "예측3시간_대": float(forecast.sum()),
        METRICS[2]: float(abs(forecast.sum() - actual.sum())),
    }


def compare(cases, all_events, additional=()):
    evaluated = [*cases, *additional]
    pairs = pf.replay(
        [{"scenario": "R1120", "people": c.event.audience} for c in evaluated]
    )
    for c, pair in zip(evaluated, pairs, strict=True):
        curve = pair["60분보정"]["5분_출차대수"]
        c.shifted = np.array((curve + [0] * 36)[:36])
    scores, curves = [], []
    later = {e.tour for e in all_events if e.day >= SPLIT}
    earlier = {e.tour for e in all_events if e.day < SPLIT}
    for split, test in [(FORWARD, cases), (LOTO, cases), (EXTRA, additional)]:
        for c in test:
            train = [b for b in cases if b.event.tour != c.event.tour]
            if split in (FORWARD, EXTRA):
                if c.event.day < SPLIT or c.event.tour in earlier:
                    continue
                train = [
                    b
                    for b in train
                    if b.event.day < SPLIT and b.event.tour not in later
                ]
            similar, neighbors = analog(c, train)
            contextual, contextual_neighbors = analog(c, train, use_overlap=True)
            weather, weather_neighbors = analog(c, train, use_weather=True)
            advance, advance_neighbors = analog(c, train, use_intake=False)
            total = similar.sum()
            forecasts = {
                WEATHER: project_peak(weather, c.shifted),
                ADVANCE: project_peak(advance, c.shifted),
                PROJECTED: project_peak(similar, c.shifted),
                OVERLAP: contextual,
                PROJECTED_OVERLAP: project_peak(contextual, c.shifted),
                RAW: c.shifted,
                BACKGROUND: c.shifted + c.normal_out,
                SIMILAR: similar,
                HYBRID: scale_to_total(c.shifted, total),
                # 시간대별 평시값의 차이로 공동 피크가 쪼개지지 않도록 36구간 평균을 쓴다.
                HYBRID_PARK: scale_to_total(c.shifted + c.normal_out.mean(), total),
            }
            key = {
                "검증": split,
                "공연일": c.event.day,
                "투어ID": c.event.tour,
                "공연명": c.event.title,
            }
            for method in METHODS:
                prediction = forecasts[method]
                chosen = (
                    contextual_neighbors
                    if method in (OVERLAP, PROJECTED_OVERLAP)
                    else neighbors
                )
                if method == WEATHER:
                    chosen = weather_neighbors
                if method == ADVANCE:
                    chosen = advance_neighbors
                scores.append(
                    {
                        **key,
                        "방법": method,
                        **score(c, prediction),
                        "학습후보투어": "|".join(sorted({b.event.tour for b in train}))
                        if method not in (RAW, BACKGROUND)
                        else "",
                        "선택참조회차": "|".join(
                            f"{b.event.tour}@{b.event.day}" for b in chosen
                        )
                        if method not in (RAW, BACKGROUND)
                        else "",
                    }
                )
            for i in range(36):
                curves.append(
                    {
                        **key,
                        "5분시작_KST": (c.end + timedelta(minutes=i * 5)).strftime(
                            eb.STAMP
                        ),
                        "종료후_분": i * 5,
                        "관측_대": int(c.observed[i]),
                        "평시_대": round(c.normal_out[i], 4),
                        **{m: float(y[i]) for m, y in forecasts.items()},
                    }
                )
    return scores, curves


def summarize(scores):
    out = []
    for split in dict.fromkeys(r["검증"] for r in scores):
        for method in METHODS:
            rows = [r for r in scores if r["검증"] == split and r["방법"] == method]
            tours = sorted({r["투어ID"] for r in rows})
            for unit in ["공연일 동일가중", "투어 동일가중"]:
                groups = (
                    [rows]
                    if unit == "공연일 동일가중"
                    else [[r for r in rows if r["투어ID"] == t] for t in tours]
                )
                out.append(
                    {
                        "검증": split,
                        "가중": unit,
                        "방법": method,
                        "공연일수": len(rows),
                        "투어수": len(tours),
                        **{
                            k: round(mean(mean(r[k] for r in g) for g in groups), 4)
                            for k in METRICS
                        },
                    }
                )
    return out


def load_inputs(workspace, monthly_dir):
    events, park_days = eb.calendar(workspace)
    classifications = eb.read_csv(
        eb.ROOT / "data/raw/data_inputs_v2/subway/day_classification_2025.csv"
    )
    controls = [
        date.fromisoformat(r["날짜"])
        for r in classifications
        if r["구분"] == "비공연일" and date.fromisoformat(r["날짜"]) not in park_days
    ]
    parking = eb.Parking(eb.load_traffic(workspace, monthly_dir))
    cases, catalog = make_cases(events, parking, controls, park_days)
    return events, park_days, classifications, controls, parking, cases, catalog


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--workspace", type=Path, default=eb.ROOT.parents[2])
    ap.add_argument("--monthly-dir", type=Path, default=Path.home() / "Downloads")
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args()
    events, park_days, classifications, controls, parking, cases, catalog = load_inputs(
        args.workspace, args.monthly_dir
    )
    notice_days = notices.notices_by_date(
        eb.read_csv(args.workspace / "outputs/2025_오륜동_공연예측/공원_공연일정.csv")
    )
    sessions = {
        r["날짜"]: r
        for r in eb.read_csv(eb.ROOT / "data/raw/kopis_v1/kspo_dome_sessions.csv")
    }
    corrected = notices.corrected_sessions(events, notice_days, sessions)
    additional, additions = make_cases(corrected, parking, controls, park_days)
    holidays = {date.fromisoformat(r["날짜"]) for r in classifications if r["공휴일"]}
    for row in additions:
        row["공원공지_예정종료_KST"] = row["KOPIS_예정종료_KST"]
        row["KOPIS_예정종료_KST"] = sessions[row["공연일"].isoformat()]["예정_종료"]
    audit = notices.add_overlap(
        [*cases, *additional],
        notice_days,
        eb.read_csv(eb.ROOT / "data/raw/kopis_v1/park_notice_weekly_times.csv"),
        holidays,
    )
    weather_path = next(
        (
            p
            for p in (args.workspace / "outputs").glob("*.csv")
            if unicodedata.normalize("NFC", p.name)
            == "올림픽공원_2025_공연_날씨_연계_원본.csv"
        ),
        None,
    )
    weather_audit = add_temperature(
        [*cases, *additional], eb.read_csv(weather_path) if weather_path else []
    )
    scores, curves = compare(cases, events, additional)
    summary = summarize(scores)
    args.out.mkdir(parents=True, exist_ok=True)
    for filename, rows in [
        ("공연전_기온근거.csv", weather_audit),
        ("주변공연_종료중첩.csv", audit),
        ("추가검증_회차근거.csv", additions),
    ]:
        if rows:
            eb.write_csv(args.out / filename, rows)
    for filename, rows in [
        ("공연일별_5분_입출차.csv", parking.table(events, catalog)),
        ("공연일_목록과_자료범위.csv", catalog),
        ("모델별_오차.csv", summary),
        ("공연일별_오차.csv", scores),
        ("5분별_예측과_관측.csv", curves),
    ]:
        eb.write_csv(args.out / filename, rows)
    if __package__:
        from .parking_curve_report import report
    else:
        from parking_curve_report import report
    report(args.out, summary, catalog, curves, FORWARD, METHODS)
    for row in summary:
        if row["가중"] == "공연일 동일가중":
            print(row)
    print(
        "달력",
        len(events),
        "평가 가능",
        len(cases),
        "검증회차의 평시 후보",
        Counter(r["평시비교방식"] for r in catalog if r["비교판정"] == "포함"),
    )


if __name__ == "__main__":
    main()
