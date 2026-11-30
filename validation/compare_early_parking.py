"""Paired replay of the unchanged pre-show predictor on the December 2025 holdout."""

import numpy as np
import pandas as pd

from . import select_encore as m
from .early_parking_archive import save

OLD = "2024+2025"
FULL = "2022+2023+2024+2025"
REFIT = "2022+2023+2024+2025_곡선재학습"
VARIANTS = {
    OLD: (),
    "2022+2024+2025": (2022,),
    "2023+2024+2025": (2023,),
    FULL: (2022, 2023),
    REFIT: (2022, 2023),
}


def run():
    rows, audits = [], []
    for name, years in VARIANTS.items():
        data = m.ParkingData(years, early_shape=name == REFIT)
        for day, target in data.test.iterrows():
            curves, audit = data.predict(day, target, data.background(day))
            ids = audit["학습일"].split("|")
            sample = data.train.loc[ids]
            assert not set(sample.가수ID) & set(data.test.가수ID)
            assert not set(sample.투어ID) & set(data.test.투어ID)
            assert data.available.loc[ids].max() < m.b.CUT
            for ref in data.meta.loc[ids, "평시참조일"]:
                assert all(date < "2025-12-01" for date in ref.split("|"))
            end = pd.Timestamp(data.meta.at[day, "종료"])
            pred = curves[m.JOINT]
            assert np.isclose(pred.sum(), audit["독립3시간총량_대"])
            audits.append(
                dict(
                    모델=name,
                    공연일=day,
                    가수ID=target.가수ID,
                    투어ID=target.투어ID,
                    **audit,
                )
            )
            rows.extend(
                dict(
                    모델=name,
                    공연일=day,
                    가수ID=target.가수ID,
                    종료후_분=i * 5,
                    시각_KST=end + i * m.e.STEP,
                    예측출차_대=value,
                )
                for i, value in enumerate(pred)
            )
    frozen = pd.DataFrame(rows)
    save(frozen, "12월_사전예측.csv")
    save(pd.DataFrame(audits), "12월_학습범위와선택.csv")
    keys = ["공연일", "종료후_분"]
    before = frozen[frozen.모델.eq(OLD)].set_index(keys)
    archived = pd.read_csv(m.OUT / "사전예측.csv").query('검증=="12월"').set_index(keys)
    assert before.index.equals(archived.index) and len(before) == 12 * 36
    np.testing.assert_allclose(before.예측출차_대, archived[m.JOINT], atol=1e-7, rtol=0)
    actual = pd.read_csv(m.e.INPUT / "검증_관측과예측.csv")[keys + ["관측출차_대"]]
    assert set(map(tuple, actual[keys].to_numpy())) == set(before.index)
    joined = frozen.merge(actual, on=keys, how="left", validate="many_to_one")
    assert (
        len(joined) == 12 * 36 * len(VARIANTS) and not joined.관측출차_대.isna().any()
    )
    save(joined, "12월_5분실측비교.csv")
    metrics = m.e.METRICS
    scores = []
    for (name, day), f in joined.groupby(["모델", "공연일"]):
        assert f.종료후_분.tolist() == list(range(0, 180, 5))
        actual_curve = f.관측출차_대.to_numpy()
        scores.append(
            dict(
                모델=name,
                공연일=day,
                가수ID=f.가수ID.iloc[0],
                종료근거=data.meta.at[day, "종료근거"],
                관측피크_분=int(np.argmax(actual_curve)) * 5,
                **m.b.m.score_arrays(
                    pd.Timestamp(data.meta.at[day, "종료"]),
                    actual_curve,
                    f.예측출차_대.to_numpy(),
                ),
            )
        )
    table = pd.DataFrame(scores)
    save(table, "12월_회차별오차.csv")
    primary = table[table.종료근거.ne(m.b.ASSUMED)]
    threshold = (
        data.curves.loc[data.train.index[data.train.index.str.startswith("2025")]]
        .idxmax(axis=1)
        .quantile(0.75)
    )
    result = []
    for label, frame in [
        ("공지9회", primary),
        ("늦은피크", primary[primary.관측피크_분.ge(threshold)]),
        ("성시경", primary[primary.가수ID.eq("성시경")]),
        ("전체12회", table),
    ]:
        for weighting in ["회차", "가수"]:
            base = (
                frame
                if weighting == "회차"
                else frame.groupby(["모델", "가수ID"], as_index=False)[metrics].mean()
            )
            means = base.groupby("모델")[metrics].mean()
            for name in VARIANTS:
                result.append(
                    dict(
                        범위=label,
                        가중=weighting,
                        모델=name,
                        회차=frame.공연일.nunique(),
                        가수=frame.가수ID.nunique(),
                        **means.loc[name],
                        **{
                            f"기존대비차이_{k}": means.at[name, k] - means.at[OLD, k]
                            for k in metrics
                        },
                    )
                )
    save(pd.DataFrame(result), "오차비교.csv")


if __name__ == "__main__":
    run()
