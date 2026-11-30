import numpy as np
import pandas as pd

from validation import (
    compare_parking_2019 as evaluation,
    history_parking_2019 as history,
)
from validation import select_encore as model


def test_recorded_months_and_schedule_match_the_augmented_curves():
    audit = pd.read_csv(history.OUT / "원본3개_수록범위.csv")
    assert audit.실제입차월.tolist() == ["2019-10", "2019-11", "2019-07"]
    assert audit.원본행.sum() == audit.출차확인.sum() + audit.출차시각미상.sum()
    assert audit[["파일내중복", "파일간중복"]].sum().sum() == 0
    daily = pd.read_csv(history.OUT / "실제날짜별_확인차량.csv", index_col="날짜")
    assert daily.loc["2019-12-01":, ["입차", "출차"]].isna().all().all()
    assert daily.출차.sum() == audit.출차확인.sum()
    events = pd.read_csv(history.OUT / "공연일정_학습판정.csv", index_col="공연일")
    accepted = events[events.판정.eq("학습")]
    july = accepted.loc[accepted.index.str.startswith("2019-07")]
    assert list(july.index.str[-2:]) == ["19", "20", "21", "26", "27", "28"]
    assert accepted.index.max() == "2019-11-30"
    assert set(events.loc["2019-12-01":].판정) == {"12월 차량 자료 미수록"}
    bins = pd.read_csv(
        history.OUT / "차량_5분_2019.csv.gz", index_col=0, parse_dates=True
    )
    curves = pd.read_csv(history.OUT / "추가_공연별5분출차.csv").pivot(
        index="공연일", columns="종료후_분", values="출차_대"
    )
    for ds, show in accepted.iterrows():
        ix = pd.date_range(show.종료, periods=36, freq="5min")
        assert bins.loc[ix].입차기준일수록.all()
        np.testing.assert_array_equal(curves.loc[ds], bins.loc[ix, "출차"])


def test_new_show_option_matches_held_artist_replay():
    data = model.ParkingData((2022, 2023), returning_history=True)
    ds = data.train.loc["2025":].query('가수ID == "아이유"').index[0]
    row, meta = data.train.loc[ds], data.meta.loc[ds]
    spec = dict(
        공연일=ds,
        가수ID="IU",
        투어ID=row.투어ID,
        공연명=meta.공연명,
        시작_KST=pd.Timestamp(meta.시작).strftime("%H:%M"),
        러닝타임=row.러닝타임,
        주변행사수=int(row.주변행사수),
        공휴일=bool(row.일요일공휴일),
        기온_전날예보=row.기온_전날예보,
        강수_전날예보=row.강수_전날예보,
    )
    spec["2019년차량학습"] = True
    result = model.default_show(spec)
    pred = pd.read_csv(history.OUT / "61회_사전예측.csv", index_col="공연일").loc[
        ds, evaluation.ALL
    ]
    np.testing.assert_allclose(result["5분출차_대"], pred, rtol=0, atol=1e-7)
    audit = result["선택"]
    assert len(audit["추가2019참조일"].split("|")) == 12
    assert (
        "2019-11-23" not in audit["학습일"]
        and "2019-11-24" not in audit["추가변수_참조일"]
    )
