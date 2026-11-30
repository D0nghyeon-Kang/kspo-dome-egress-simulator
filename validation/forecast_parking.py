"""공연 전에도 알 수 있는 입력으로 향후 회차의 공원 전체 5분 출차를 예측한다."""

import argparse
import os
import sys
from tempfile import TemporaryDirectory
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

if __package__:
    from . import (
        compare_parking_curves as model,
        parking_event_bins as eb,
        select_encore as selector,
    )
else:
    import compare_parking_curves as model
    import parking_event_bins as eb
    import select_encore as selector


def forecast(event, cases, controls, park_days, parking, as_of=None):
    start, end = eb.at(event.day, event.first_start), eb.at(event.day, event.end)
    if end < start:
        end += timedelta(days=1)
    cutoff = min(start, as_of) if as_of else start
    controls = [
        d for d in controls if end + (d - event.day) + timedelta(hours=3) <= cutoff
    ]
    train = [
        c
        for c in cases
        if c.event.tour != event.tour and c.end + timedelta(hours=3) <= cutoff
    ]
    # 월별 원본을 우선하며, 자정을 넘어도 계속 같은 원본에 수록된 참조일을 사용한다.
    for src in eb.NAMES:
        label, refs = model.reference_days(
            event, controls, parking, src, start - timedelta(hours=2), end, park_days
        )
        if refs:
            break
    if not refs or not train:
        raise ValueError(
            "예측 가능한 평시 참조일 또는 다른 투어의 이전 공연이 없습니다."
        )
    normal = np.mean(
        [parking.window(src, end + (d - event.day), 36, 1) for d in refs], axis=0
    )
    target = model.Case(event, end, None, None, normal, None)
    analog, neighbors = model.analog(target, train, use_intake=False)
    shifted = model.pf.replay([{"scenario": "R1120", "people": event.audience}])[0][
        "60분보정"
    ]["5분_출차대수"]
    projected = model.project_peak(analog, (shifted + [0] * 36)[:36])
    peak = model.peaks(projected)
    near_peak = model.near_peaks(projected)
    return [
        {
            "5분시작_KST": (end + timedelta(minutes=i * 5)).strftime(eb.STAMP),
            "예측출차_대": float(v),
            "최대의95%이상": int(any(a <= i * 5 < b for a, b in near_peak)),
            "공동피크": int(any(a <= i * 5 < b for a, b in peak)),
            "유사공연원곡선_대": float(analog[i]),
            "평시출차_대": float(normal[i]),
            "예측기준종료_KST": end.strftime(eb.STAMP),
            "투어ID": event.tour,
            "예상관객수": event.audience,
            "전날공지_주변행사수": event.nearby,
            "참조공연": "|".join(f"{c.event.tour}@{c.event.day}" for c in neighbors),
            "평시자료": eb.NAMES[src],
            "평시비교": label,
            "평시참조일": "|".join(map(str, refs)),
        }
        for i, v in enumerate(projected)
    ]


def score_saved(forecast_path, minute_counts):
    rows = eb.read_csv(forecast_path)
    if len(rows) != 36:
        raise ValueError("예측 파일은 연속 36개 구간이어야 합니다.")
    end = datetime.fromisoformat(rows[0]["예측기준종료_KST"])
    if any(
        datetime.fromisoformat(r["5분시작_KST"]) != end + timedelta(minutes=i * 5)
        or datetime.fromisoformat(r["예측기준종료_KST"]) != end
        for i, r in enumerate(rows)
    ):
        raise ValueError("예측 기준 종료 또는 5분 시각이 일치하지 않습니다.")
    forecast_values = np.asarray([float(r["예측출차_대"]) for r in rows])
    if not np.isfinite(forecast_values).all() or (forecast_values < 0).any():
        raise ValueError("예측 출차 대수의 범위를 확인하세요.")
    actual, coverage = model.pf.observed_window(minute_counts, end)
    metrics = (
        model.score_arrays(end, np.asarray(actual), forecast_values) if actual else {}
    )
    return {
        "기준종료_KST": end.strftime(eb.STAMP),
        "관측상태": "수록" if actual else "미확인",
        "수록_분": coverage,
        "필요_분": 180,
        **{k: metrics.get(k) for k in model.METRICS},
        "예측3시간_대": float(forecast_values.sum()),
        "관측3시간_대": sum(actual) if actual else None,
        "예측피크_KST": model.pf.bands(end, model.peaks(forecast_values)),
        "관측피크_KST": metrics.get("관측피크_KST"),
    }


def score_cli(args):
    ap = argparse.ArgumentParser(
        description="저장된 공연일 5분 출차 예측을 분 단위 실측과 비교"
    )
    ap.add_argument("forecast", type=Path)
    ap.add_argument("observed", type=Path)
    ap.add_argument("--out", required=True, type=Path)
    options = ap.parse_args(args)
    if options.out.resolve() in {
        options.forecast.resolve(),
        options.observed.resolve(),
    }:
        ap.error("채점 결과를 별도 파일로 지정하세요.")
    try:
        result = score_saved(options.forecast, options.observed)
    except (KeyError, ValueError) as exc:
        ap.error(str(exc))
    options.out.parent.mkdir(parents=True, exist_ok=True)
    eb.write_csv(options.out, [result])
    print(result)


def show_spec(day, tour, artist, start, end, nearby, *, holiday=None, title=None):
    meta = selector.pd.read_csv(
        selector.e.INPUT / "전체공연_학습판정.csv", index_col="공연일"
    )
    ds = day.isoformat()
    row = (
        meta.loc[ds]
        if ds in meta.index and tour in (meta.at[ds, "투어ID"], meta.at[ds, "KOPIS_ID"])
        else None
    )
    known_holidays = set(
        selector.pd.read_csv(selector.e.INPUT / "공휴일_2025.csv").날짜
    )
    return {
        "공연일": ds,
        "가수ID": artist or (row.가수ID if row is not None else "미확인" + tour),
        "투어ID": tour,
        "공연명": title or (row.공연명 if row is not None else artist or tour),
        "시작_KST": start.strftime("%H:%M"),
        "러닝타임": (end - start).total_seconds() / 60,
        "주변행사수": nearby,
        "공휴일": ds in known_holidays if holiday is None else holiday,
    }


def default_rows(show):
    made = selector.default_show(show)
    end = datetime.fromisoformat(made["예정종료_KST"])
    curve = np.asarray(made["5분출차_대"])
    peaks = model.peaks(curve)
    near = model.near_peaks(curve)
    nearby_ends = made["선택"]["주변예정종료_KST"]
    return [
        {
            "5분시작_KST": (end + timedelta(minutes=i * 5)).strftime(eb.STAMP),
            "예측기준종료_KST": end.strftime(eb.STAMP),
            "방법": made["방법"],
            "예측분기": made["선택"]["기본분기"],
            "예측출차_대": v,
            "보정전_61회조합_대": made["보정전_61회조합_5분출차_대"][i],
            "공동피크": int(any(a <= 5 * i < b for a, b in peaks)),
            "최대의95%이상": int(any(a <= 5 * i < b for a, b in near)),
            "투어ID": show["투어ID"],
            "전날공지_주변행사수": show["주변행사수"],
            "회당규모_석": made["선택"]["공연전_변수"]["회당규모_석"],
            "주변예정종료_KST": "미확인" if nearby_ends is None else "|".join(nearby_ends),
            "평시출차_대": made["평시5분_대"][i],
            "평시비교": made["선택"]["평시비교"],
            "평시참조일": made["선택"]["평시참조일"],
            "참조공연": made["선택"]["학습일"],
        }
        for i, v in enumerate(curve)
    ]


def main():
    if sys.argv[1:2] == ["score"]:
        return score_cli(sys.argv[2:])
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--day", type=date.fromisoformat, required=True)
    ap.add_argument("--tour", required=True, help="동일 투어를 제외할 KOPIS ID")
    ap.add_argument("--start", required=True, help="공식 시작 HH:MM")
    ap.add_argument("--end", required=True, help="예측에 사용할 종료 HH:MM, 5분 단위")
    ap.add_argument("--audience", type=int, help="예상 관람객 수")
    ap.add_argument(
        "--nearby", required=True, type=int, help="전날까지 공지된 주변 행사 수"
    )
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--workspace", type=Path, default=eb.ROOT.parents[2])
    ap.add_argument("--monthly-dir", type=Path, default=Path.home() / "Downloads")
    ap.add_argument(
        "--artist",
        help="주가수 이름. 새 가수의 이름이 없으면 해당 투어 ID로만 이력을 찾습니다.",
    )
    ap.add_argument("--title", help="공지 공연명")
    ap.add_argument("--seats", type=int, help="공연 전 확인한 회차 좌석 규모")
    ap.add_argument(
        "--nearby-end",
        action="append",
        help="주변 회차별 예정 종료 YYYY-MM-DD HH:MM (KST)",
    )
    ap.add_argument(
        "--holiday", action="store_true", default=None, help="공휴일로 지정"
    )
    ap.add_argument(
        "--legacy", action="store_true", help="이전 유사곡선과 60분 피크 조합 재현"
    )
    args = ap.parse_args()
    if args.out.exists():
        ap.error("같은 경로에 이미 예측이 있습니다. 별도 경로를 지정하세요.")
    try:
        times = [datetime.strptime(t, "%H:%M") for t in (args.start, args.end)]
        if (
            (args.audience is not None and args.audience <= 0)
            or args.nearby < 0
            or any(t.minute % 5 for t in times)
        ):
            raise ValueError(
                "양의 관객 수, 0 이상 행사 수, 5분 단위 시작·종료가 필요합니다."
            )
        if args.legacy:
            if not args.audience:
                ap.error("--legacy에는 --audience가 필요합니다.")
            _, park_days, _, controls, parking, cases, _ = model.load_inputs(
                args.workspace, args.monthly_dir
            )
            event = eb.CalendarDay(
                args.day,
                "",
                args.tour,
                args.start,
                args.start,
                args.end,
                args.nearby,
                args.audience,
                "",
                "사용자 입력",
            )
            now_kst = datetime.now(ZoneInfo("Asia/Seoul"))
            rows = forecast(
                event, cases, controls, park_days, parking, now_kst.replace(tzinfo=None)
            )
        else:
            start, end = (datetime.combine(args.day, t.time()) for t in times)
            if end < start:
                end += timedelta(days=1)
            show = show_spec(
                args.day,
                args.tour,
                args.artist,
                start,
                end,
                args.nearby,
                holiday=args.holiday,
                title=args.title,
            )
            if args.seats is not None:
                show["회당규모_석"] = args.seats
            if args.nearby_end is not None:
                show["주변예정종료_KST"] = args.nearby_end
            rows = default_rows(show)
    except ValueError as exc:
        ap.error(str(exc))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    issued = datetime.now(ZoneInfo("Asia/Seoul")).isoformat(timespec="seconds")
    for row in rows:
        row["계산시각_KST"] = issued
        row.setdefault("방법", model.ADVANCE)
    with TemporaryDirectory(dir=args.out.parent) as temp:
        complete = Path(temp) / "forecast.csv"
        eb.write_csv(complete, rows)
        try:
            os.link(complete, args.out)
        except FileExistsError:
            ap.error("다른 실행이 이미 같은 경로에 예측을 저장했습니다.")
    print(
        f"{len(rows)}개 5분 구간, 3시간 예측 {sum(r['예측출차_대'] for r in rows):.1f}대",
        args.out,
    )


if __name__ == "__main__":
    main()
