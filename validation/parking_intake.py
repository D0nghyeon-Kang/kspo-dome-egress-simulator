"""Update a frozen parking forecast at show start using the preceding two hours of entries."""

import argparse
from functools import lru_cache
import json
from numbers import Real
from pathlib import Path

import numpy as np
import pandas as pd

if __package__:
    from . import parking_context as context, select_encore as model
else:
    import parking_context as context
    import select_encore as model

OUT = model.e.INPUT / "시작직전_입차총량보정"
STEP = pd.Timedelta(minutes=5)
WINDOW = pd.Timedelta(hours=2)


@lru_cache(maxsize=2)
def traffic(include_2019):
    files = [
        model.EARLY_PARKING / "차량_5분_2022_2023.csv.gz",
        model.e.INPUT / "차량_5분_2024_2025.csv.gz",
    ]
    if include_2019:
        files = [model.e.INPUT / "2019년_차량추가" / "차량_5분_2019.csv.gz"]
    return pd.concat(
        [
            pd.read_csv(
                f,
                usecols=["시각_KST", "입차", "입차기준일수록"],
                index_col="시각_KST",
                parse_dates=True,
            )
            for f in files
        ],
        verify_integrity=True,
    ).sort_index()


def count_window(frame, start):
    if start.floor("5min") != start:
        raise ValueError("공연 시작은 5분 경계여야 합니다.")
    grid = pd.date_range(start - WINDOW, periods=24, freq=STEP)
    rows = frame.reindex(grid)
    if (
        rows.isna().any().any()
        or not rows.입차기준일수록.all()
        or (rows.입차 < 0).any()
    ):
        raise ValueError(f"{start} 시작 직전 24개 입차 구간 중 미확인 구간이 있습니다.")
    return int(rows.입차.sum())


@lru_cache(maxsize=4096)
def archive_count(start):
    return count_window(traffic(start.year == 2019), start)


def normal_intake(start, refs):
    refs = pd.DatetimeIndex(refs)
    if (
        refs.empty
        or refs.has_duplicates
        or refs.hasnans
        or (refs >= start.normalize()).any()
        or not refs.equals(refs.normalize())
    ):
        raise ValueError("공연일보다 이른 평시참조일이 필요합니다.")
    clock = start - start.normalize()
    return float(np.mean([archive_count(day + clock) for day in refs]))


@lru_cache(maxsize=1024)
def historical_intake(start, references):
    expected = normal_intake(start, pd.to_datetime(references.split("|")))
    return np.log2((archive_count(start) + 1) / (expected + 1))


def fit(data, day, target):
    """Fit the response to additional entries around the typical comparable event."""
    cutoff = min(pd.Timestamp(day), model.b.CUT)
    related, _ = data.matches(data.train, target)
    pool = data.train.loc[~related & data.available.lt(cutoff)]
    if pool.empty:
        raise model.InsufficientHistory(
            "입차와 출차를 함께 확인한 과거 다른 가수 공연이 없습니다."
        )
    meta = data.meta.loc[pool.index]
    x = np.array(
        [
            historical_intake(pd.Timestamp(row.시작), row.평시참조일)
            for row in meta.itertuples()
        ]
    )
    y = np.log2(
        (data.curves.loc[pool.index].sum(axis=1).to_numpy() + 1)
        / (pool.평시출차.to_numpy() + 1)
    )
    w = model.weights(pool, target)
    x_mean = float(w @ x)
    dx = x - x_mean
    variance = float(w @ (dx * dx))
    slope = float(w @ (dx * (y - w @ y)) / variance) if variance > 1e-12 else 0.0
    # Freeze a monotonic, at-most-proportional elasticity before evaluation.
    return dict(
        입차탄력성=float(np.clip(slope, 0, 1)),
        기대로그입차배율=x_mean,
        최소로그입차배율=float(x.min()),
        최대로그입차배율=float(x.max()),
        학습회차=len(pool),
        학습가수수=pool.가수ID.nunique(),
        학습일="|".join(pool.index),
        학습마감_KST=str(cutoff),
    )


def adjust(curve, entries, normal, calibration):
    curve = np.asarray(curve, dtype=float)
    if curve.shape != (36,) or not np.isfinite(curve).all() or (curve < 0).any():
        raise ValueError("전날 출차예측은 유한한 0 이상 값 36개여야 합니다.")
    if (
        isinstance(entries, bool)
        or not isinstance(entries, Real)
        or not np.isfinite(entries)
        or entries < 0
        or not float(entries).is_integer()
    ):
        raise ValueError("직전 2시간 입차 대수는 0 이상 정수여야 합니다.")
    if not np.isfinite(normal) or normal < 0:
        raise ValueError("평시 2시간 평균 입차 대수를 확인하세요.")
    x = float(np.log2((entries + 1) / (normal + 1)))
    supported = np.clip(
        x, calibration["최소로그입차배율"], calibration["최대로그입차배율"]
    )
    factor = float(
        2 ** (calibration["입차탄력성"] * (supported - calibration["기대로그입차배율"]))
    )
    # One positive scalar preserves the entire normalized curve, zeros and joint peaks.
    return curve * factor, dict(
        직전2시간입차_대=int(entries),
        로그입차배율=x,
        적용로그입차배율=float(supported),
        총량배율=factor,
    )


def prepare(data, day, target, start, refs, normal=None):
    if normal is None:
        normal = normal_intake(start, refs)
    elif (
        isinstance(normal, bool)
        or not isinstance(normal, Real)
        or not np.isfinite(normal)
        or normal < 0
    ):
        raise ValueError("평시2시간입차_대는 0 이상인 평균 대수여야 합니다.")
    return dict(
        **fit(data, day, target),
        시작_KST=str(start),
        가수ID=target.가수ID,
        투어ID=target.투어ID,
        평시2시간입차_대=float(normal),
        입차평시참조일="|".join(str(pd.Timestamp(d).date()) for d in refs),
    )


def prepare_frozen(frozen, show):
    """For snapshots that predate calibration metadata, keep every frozen curve value."""
    data = model.ParkingData((2022, 2023), returning_history=True)
    if show.get("2019년차량학습", False):
        context.add_2019_history(data, context.archived_context(), (7, 10, 11))
    spec = {**show, "평시5분_대": frozen["평시5분_대"]}
    day, end, target, _ = model.show_inputs(spec, data)
    start = pd.Timestamp(f"{day} {show['시작_KST']}")
    if (
        day != frozen["공연일"]
        or end != pd.Timestamp(frozen["예정종료_KST"])
        or ("가수ID" in frozen and target.가수ID != frozen["가수ID"])
        or ("투어ID" in frozen and target.투어ID != frozen["투어ID"])
        or ("시작_KST" in frozen and start != pd.Timestamp(frozen["시작_KST"]))
    ):
        raise ValueError("공연 입력과 저장된 전날 회차가 다릅니다.")
    normal = show.get("평시2시간입차_대")
    refs = []
    if normal is None:
        saved_refs = frozen["선택"].get("평시참조일")
        refs = (
            pd.to_datetime(saved_refs.split("|"))
            if saved_refs
            else data.future_reference_days(day, end)
        )
    return prepare(data, day, target, start, refs, normal)


def update_frozen(frozen, entries, show=None):
    if "출차_예측" in frozen:  # Existing run_show snapshot or parking supplement.
        frozen = frozen["출차_예측"]["기본모델"]
    calibration = frozen.get("입차보정_준비")
    if calibration is None:
        if show is None:
            raise ValueError(
                "이전 형식의 전날 예측에는 --show로 같은 공연 입력 JSON을 지정하세요."
            )
        calibration = prepare_frozen(frozen, show)
    curve = frozen["5분출차_대"]
    updated, audit = adjust(
        curve, entries, calibration["평시2시간입차_대"], calibration
    )
    return dict(
        공연일=frozen["공연일"],
        가수ID=calibration["가수ID"],
        투어ID=calibration["투어ID"],
        시작_KST=calibration["시작_KST"],
        예정종료_KST=frozen["예정종료_KST"],
        방법="직전 2시간 입차 총량 보정",
        전날방법=frozen["방법"],
        전날_5분출차_대=curve,
        전날_3시간총출차_대=float(np.sum(curve)),
        피크구간시작_KST=frozen["피크구간시작_KST"],
        **{"5분출차_대": updated.tolist(), "3시간총출차_대": float(updated.sum())},
        보정근거={**calibration, **audit},
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--forecast",
        type=Path,
        required=True,
        help="입차보정준비를 켜고 저장한 전날 예측 JSON",
    )
    parser.add_argument(
        "--intake",
        type=int,
        required=True,
        help="공연 시작 직전 120분의 공원 전체 입차 대수",
    )
    parser.add_argument(
        "--show", type=Path, help="보정 준비값이 없는 이전 전날 예측의 공연 입력 JSON"
    )
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        show = json.loads(args.show.read_text()) if args.show else None
        updated = update_frozen(
            json.loads(args.forecast.read_text()), args.intake, show
        )
        payload = json.dumps(updated, ensure_ascii=False, indent=2, allow_nan=False)
        with args.out.open("x", encoding="utf-8") as f:
            f.write(payload + "\n")
    except (ValueError, KeyError, OSError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
