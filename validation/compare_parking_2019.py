"""Replay the same 61 held-out artist/tour dates before and after adding verified 2019 visits."""

import numpy as np
import pandas as pd

from . import history_parking_2019 as history, parking_context as c, select_encore as m

BASE = "기존 기본 모델"
AUTUMN = "2019년 10·11월 추가"
ALL = "2019년 7·10·11월 추가"


def replay(label, months, frozen):
    data = m.ParkingData((2022, 2023), returning_history=True)
    archive = c.archived_context()
    if months:
        archive = c.add_2019_history(data, archive, months)
    cases = pd.concat(
        [data.train.loc["2025":], data.test], verify_integrity=True
    ).sort_index()
    forecasts, audits = [], []
    for _, group in cases.groupby(["가수ID", "투어ID"]):
        hidden = c.exclude(data, group.iloc[0])
        for ds, target in group.iterrows():
            if (
                hidden.matches(hidden.train, target)[0].any()
                or hidden.matches(hidden.end_records, target)[0].any()
            ):
                hidden = c.exclude(data, target)
            assert not hidden.matches(hidden.train, target)[0].any()
            assert not hidden.matches(hidden.end_records, target)[0].any()
            end = pd.Timestamp(data.meta.at[ds, "종료"])
            params = c.context_for_show(archive, ds, target, end)
            preds, audit = c.forecasts(
                hidden, archive, ds, target, data.background(ds), params
            )
            cutoff = min(pd.Timestamp(ds), m.b.CUT)
            assert not audit["직접참조일"]
            for field in ("학습일", "추가변수_참조일"):
                days = audit[field].split("|")
                assert not data.matches(data.train.loc[days], target)[0].any()
                assert data.available.loc[days].lt(cutoff).all()
            days19 = [
                d for d in audit["추가변수_참조일"].split("|") if d.startswith("2019")
            ]
            audits.append(
                dict(
                    공연일=ds,
                    방법=label,
                    가수=target.가수ID,
                    투어=target.투어ID,
                    추가2019참조회차=len(days19),
                    추가2019참조일="|".join(days19),
                    **audit,
                )
            )
            curve = preds[c.BOTH]
            if label == BASE:
                np.testing.assert_allclose(curve, frozen.loc[ds], atol=1e-7, rtol=0)
            assert curve.shape == (36,) and np.isfinite(curve).all()
            forecasts.extend(
                dict(공연일=ds, 종료후_분=i * 5, 방법=label, 예측출차_대=value)
                for i, value in enumerate(curve)
            )
    for fn in (
        m.ParkingData.window,
        m.ParkingData.residual,
        m.ParkingData.background,
        m.ParkingData.fit_shape,
        m.ParkingData.select_total,
    ):
        fn.cache_clear()
    return forecasts, audits


def main():
    frozen = pd.read_csv(c.OUT / "미학습가수_사전예측.csv").pivot(
        index="공연일", columns="종료후_분", values=c.BOTH
    )
    assert frozen.shape == (61, 36)
    curves, splits = [], []
    for label, months in [(BASE, ()), (AUTUMN, (10, 11)), (ALL, (7, 10, 11))]:
        p, a = replay(label, months, frozen)
        curves.extend(p)
        splits.extend(a)
        print(f"{label} — {len(a)}회 예측", flush=True)
    predictions = pd.DataFrame(curves).pivot(
        index=["공연일", "종료후_분"], columns="방법", values="예측출차_대"
    )
    predictions = predictions[[BASE, AUTUMN, ALL]].rename_axis(columns=None)
    history.save(predictions.reset_index(), "61회_사전예측.csv")
    splits = pd.DataFrame(splits).sort_values(["공연일", "방법"])
    history.save(splits, "61회_학습근거.csv")
    # Load held-out ground truth only after every prediction has been saved.
    dec = pd.read_csv(m.e.INPUT / "검증_관측과예측.csv").pivot(
        index="공연일", columns="종료후_분", values="관측출차_대"
    )
    data = m.ParkingData((2022, 2023), returning_history=True)
    truth = pd.concat(
        [data.curves.loc[frozen.index.difference(dec.index)], dec],
        verify_integrity=True,
    ).sort_index()
    assert truth.index.equals(frozen.index) and truth.columns.equals(frozen.columns)
    metric = m.b.m.METRICS
    reports = []
    for ds, observed in truth.iterrows():
        r = data.meta.loc[ds]
        for method in predictions:
            curve = predictions.loc[ds, method]
            assert curve.index.equals(observed.index)
            reports.append(
                dict(
                    공연일=ds,
                    가수=r.가수ID,
                    투어=r.투어ID,
                    방법=method,
                    **m.b.m.score_arrays(
                        pd.Timestamp(r.종료), observed.to_numpy(), curve.to_numpy()
                    ),
                )
            )
    reports = pd.DataFrame(reports)
    history.save(reports, "61회_회차별오차.csv")
    summary = []
    for window, sample in [
        ("전체", reports),
        ("1–11월", reports[reports.공연일.lt("2025-12")]),
        ("12월", reports[reports.공연일.ge("2025-12")]),
    ]:
        ref = sample.loc[sample.방법.eq(BASE), metric].mean()
        for name, rows in sample.groupby("방법", sort=False):
            values = rows[metric].mean()
            assert rows[metric].notna().all().all()
            summary.append(
                dict(
                    구간=window,
                    방법=name,
                    회차=len(rows),
                    가수수=rows.가수.nunique(),
                    **values.to_dict(),
                    **(values - ref).add_prefix("기존대비_").to_dict(),
                )
            )
    table = pd.DataFrame(summary)
    history.save(table, "성능비교.csv")
    print(table.round(2).to_string(index=False))


if __name__ == "__main__":
    main()
