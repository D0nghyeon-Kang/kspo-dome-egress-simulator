"""Paired chronological replay of all 61 qualified days, hiding each artist and tour."""

import numpy as np
import pandas as pd

from . import parking_context as c
from . import select_encore as m
from .parking_context import exclude


def write(frame, name):
    frame.to_csv(c.OUT / name, index=False, encoding="utf-8-sig")


def main():
    data = m.ParkingData((2022, 2023), returning_history=True)
    c.build(data)
    archive = c.archived_context()
    cases = pd.concat(
        [data.train.loc["2025":], data.test], verify_integrity=True
    ).sort_index()
    curves, audit = [], []
    for (_, _), group in cases.groupby(["가수ID", "투어ID"]):
        hidden = exclude(data, group.iloc[0])
        for ds, target in group.iterrows():
            end = pd.Timestamp(data.meta.at[ds, "종료"])
            features = c.context_for_show(archive, ds, target, end)
            np.testing.assert_allclose(
                features.to_numpy(),
                archive.loc[ds, [c.SEAT, *c.TIMING]].to_numpy(dtype=float),
                equal_nan=True,
            )
            if (
                hidden.matches(hidden.train, target)[0].any()
                or hidden.matches(hidden.end_records, target)[0].any()
            ):
                hidden = exclude(data, target)
            pred, info = c.forecasts(
                hidden, archive, ds, target, data.background(ds), features
            )
            assert not info["직접참조일"]
            dates = info["학습일"].split("|")
            assert not data.matches(data.train.loc[dates], target)[0].any()
            assert data.available.loc[dates].lt(min(pd.Timestamp(ds), m.b.CUT)).all()
            audit.append(
                dict(공연일=ds, 가수=target.가수ID, 투어=target.투어ID, **info)
            )
            curves.extend(
                dict(
                    공연일=ds,
                    종료후_분=5 * i,
                    **{name: v[i] for name, v in pred.items()},
                )
                for i in range(36)
            )
    forecasts = pd.DataFrame(curves).sort_values(["공연일", "종료후_분"])
    write(forecasts, "미학습가수_사전예측.csv")
    write(pd.DataFrame(audit).sort_values("공연일"), "학습근거.csv")
    obs_dec = pd.read_csv(m.e.INPUT / "검증_관측과예측.csv").pivot(
        index="공연일", columns="종료후_분", values="관측출차_대"
    )
    actual = pd.concat(
        [data.curves.loc[cases.index.difference(obs_dec.index)], obs_dec],
        verify_integrity=True,
    )
    reports = []
    for ds, grp in forecasts.groupby("공연일"):
        assert grp.종료후_분.tolist() == list(range(0, 180, 5))
        for method in (c.BASE, c.SEATS_ONLY, c.CLOCKS_ONLY, c.BOTH):
            reports.append(
                dict(
                    공연일=ds,
                    가수=cases.at[ds, "가수ID"],
                    투어=cases.at[ds, "투어ID"],
                    방법=method,
                    **m.b.m.score_arrays(
                        pd.Timestamp(data.meta.at[ds, "종료"]),
                        actual.loc[ds].to_numpy(),
                        grp[method].to_numpy(),
                    ),
                )
            )
    reports = pd.DataFrame(reports)
    metrics = m.b.m.METRICS
    # The strict version of the previous combination must reproduce each stored error.
    prior = pd.read_csv(m.RETURNING / "가수이력을_가린_2025년_날짜순_진단.csv")

    def previous(label):
        return prior[prior.검증조건.eq(label)].set_index("공연일")[metrics]

    ref = (
        previous("가수·투어 가림")
        .combine_first(previous("다른 가수 유사 공연"))
        .sort_index()
    )
    ours = reports[reports.방법.eq(c.BASE)].set_index("공연일")[metrics].sort_index()
    assert len(ours) == 61 and ours.index.equals(ref.index)
    np.testing.assert_allclose(ours, ref, atol=1e-6, rtol=0)
    write(reports, "회차별_오차.csv")
    summaries = []
    for label, sample in [
        ("전체", reports),
        ("1–11월", reports[reports.공연일.lt("2025-12")]),
        ("12월", reports[reports.공연일.ge("2025-12")]),
    ]:
        for method, group in sample.groupby("방법", sort=False):
            summaries.append(
                dict(
                    구간=label,
                    방법=method,
                    회차=len(group),
                    가수수=group.가수.nunique(),
                    **group[metrics].mean().to_dict(),
                )
            )
    table = pd.DataFrame(summaries)
    write(table, "성능비교.csv")
    print(table.round(2).to_string(index=False))


if __name__ == "__main__":
    main()
