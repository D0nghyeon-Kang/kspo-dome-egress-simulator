import numpy as np
import pandas as pd

from validation import parking_context as c
from validation import select_encore as m


def test_complete_or_unknown_schedules_and_missing_weights():
    archive = c.archived_context()
    day = "2025-12-13"
    row = archive.loc[day]
    ctx = c.context_for_show(
        archive,
        day,
        row[["가수ID", "투어ID", "주변행사수"]],
        pd.Timestamp(row.예정종료_KST),
    )
    assert ctx[c.TIMING].isna().all()
    weights = np.array([0.2, 0.4, 0.4])
    frame = pd.DataFrame({c.SEAT: [np.nan, 9000, 15000]})
    new = c.reweight(weights, frame, pd.Series({c.SEAT: 9000}), [c.SEAT], 3000)
    np.testing.assert_allclose(new, [0.2, 0.64, 0.16])
    assert c.timing([], pd.Timestamp("2025-01-01")) == [0, 0, 0]
    assert c.timing(["2025-12-27 00:10"], pd.Timestamp("2025-12-26 23:40")) == [
        0,
        0.5,
        0.5,
    ]


def test_default_selects_the_historical_combination_and_preserves_the_uncorrected_curve():
    data = m.ParkingData((2022, 2023), returning_history=True)
    prev = pd.read_csv(m.RETURNING / "가수이력을_가린_2025년_날짜순_진단.csv")
    prev = prev[prev.검증조건.eq("자료량에 따른 조합")].set_index("공연일")
    for ds in ["2025-01-10", "2025-12-26"]:
        row = pd.concat([data.train, data.test]).loc[ds]
        meta = data.meta.loc[ds]
        show = dict(
            공연일=ds,
            가수ID=row.가수ID,
            투어ID=row.투어ID,
            공연명=meta.공연명,
            시작_KST=pd.Timestamp(meta.시작).strftime("%H:%M"),
            러닝타임=row.러닝타임,
            주변행사수=int(row.주변행사수),
            공휴일=bool(row.일요일공휴일),
            기온_전날예보=row.기온_전날예보,
            강수_전날예보=row.강수_전날예보,
        )
        out = m.default_show(show)
        assert out["방법"] == c.BOTH and len(out["5분출차_대"]) == 36
        assert np.isclose(out["3시간총출차_대"], sum(out["5분출차_대"]))
        observed = (
            data.curves.loc[ds].values
            if ds in data.curves.index
            else pd.read_csv(m.e.INPUT / "검증_관측과예측.csv")
            .query("공연일 == @ds")
            .관측출차_대.to_numpy()
        )
        score = m.b.m.score_arrays(
            pd.Timestamp(meta.종료),
            observed,
            np.array(out["보정전_61회조합_5분출차_대"]),
        )
        np.testing.assert_allclose(
            [score[k] for k in m.b.m.METRICS],
            prev.loc[ds, m.b.m.METRICS].to_numpy(dtype=float),
        )
        assert out["선택"]["기본분기"] == (
            "다른 가수 유사 공연" if ds < "2025-12" else m.ARTIST_CURVE
        )
