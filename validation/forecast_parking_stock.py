"""Apply the tested pre-start recent-stock correction to a saved intake forecast."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from . import compare_parking_stock as compare, parking_stock as stock

model = stock.model


def update(forecast, show, counts, mode):
    data = model.ParkingData((2022, 2023), returning_history=True)
    day, end, target, _ = model.show_inputs(show, data)
    start = pd.Timestamp(f"{day} {show['시작_KST']}")
    if (
        day != forecast["공연일"]
        or start != pd.Timestamp(forecast["시작_KST"])
        or end != pd.Timestamp(forecast["예정종료_KST"])
        or target.가수ID != forecast["가수ID"]
        or target.투어ID != forecast["투어ID"]
        or forecast.get("방법") != "직전 2시간 입차 총량 보정"
    ):
        raise ValueError("같은 회차의 2시간 입차 보정 예측을 지정하세요.")
    rows = counts.loc[pd.to_datetime(counts.시작_KST).eq(start)].set_index("입차문")
    if (
        not rows.index.is_unique
        or set(rows.index) != set(stock.GATES)
        or ("모델입력가능" in rows and not rows.모델입력가능.eq(True).all())
        or (stock.UNKNOWN in rows and not rows[stock.UNKNOWN].eq(0).all())
    ):
        raise ValueError(
            "시작 직전 같은 시각에 확인한 입차문별 잔류 및 평시 8행이 필요합니다."
        )
    rows = rows.loc[stock.GATES]
    features = compare.stock_features(rows[stock.RECENT], rows["평시24시간잔류_대"])
    _, history = compare.input_tables()
    cutoff = min(pd.Timestamp(day), model.b.CUT)
    match, _ = data.matches(data.train, target)
    peers = data.train.loc[
        (~match) & data.available.lt(cutoff) & data.train.index.isin(history.index)
    ]
    if len(peers) < 2:
        raise ValueError("잔류 기록이 있는 이전 다른 가수·투어 회차가 부족합니다.")
    baseline = np.asarray(forecast["5분출차_대"], dtype=float)
    entry_ratio = float(forecast["보정근거"]["로그입차배율"])
    if (
        baseline.shape != (36,)
        or not np.isfinite(baseline).all()
        or (baseline < 0).any()
        or not np.isfinite(entry_ratio)
    ):
        raise ValueError("기존 36구간 출차 예측과 입차 비율을 확인하세요.")
    usual = compare.analogue_weights(
        peers,
        target,
        np.array([compare.intake_x(data, d) for d in peers.index]),
        entry_ratio,
    )
    residuals = data.curves.loc[peers.index].to_numpy() - np.stack(
        [data.background(d) for d in peers.index]
    )
    joint, volume = compare.recent_curves(
        baseline, residuals, usual, history.loc[peers.index].to_numpy(), features
    )
    curve, method = {
        "volume": (volume, compare.VOLUME),
        "curve": (joint, compare.SHORT),
    }[mode]
    return dict(
        model.show_result(
            day,
            end,
            method,
            curve,
            dict(
                잔류학습일="|".join(peers.index),
                잔류입차문=stock.GATES,
                직전24시간입차중잔류_대=int(rows[stock.RECENT].sum()),
                평시24시간잔류_대=float(rows["평시24시간잔류_대"].sum()),
            ),
        ),
        시작_KST=str(start),
        가수ID=target.가수ID,
        투어ID=target.투어ID,
        기존2시간입차_5분예측_대=baseline.tolist(),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("forecast", "show", "stock-csv", "out"):
        parser.add_argument("--" + flag, type=Path, required=True)
    parser.add_argument("--mode", choices=["volume", "curve"], default="volume")
    args = parser.parse_args()
    try:
        result = update(
            json.loads(args.forecast.read_text(encoding="utf-8-sig")),
            json.loads(args.show.read_text(encoding="utf-8-sig")),
            pd.read_csv(args.stock_csv),
            args.mode,
        )
        payload = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
        with args.out.open("x", encoding="utf-8") as out:
            out.write(payload + "\n")
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
