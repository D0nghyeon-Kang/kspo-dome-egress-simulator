import numpy as np
import pandas as pd
import pytest

from validation import parking_intake as intake, select_encore as model


def test_start_excluded_and_missing_bucket_is_unknown():
    start = pd.Timestamp("2025-12-26 19:00")
    ix = pd.date_range(start - pd.Timedelta(hours=2), start, freq="5min")
    frame = pd.DataFrame({"입차": 1, "입차기준일수록": True}, index=ix)
    frame.at[start, "입차"] = 100
    assert intake.count_window(frame, start) == 24
    frame.loc[ix[:-1], "입차"] = 0
    assert intake.count_window(frame, start) == 0
    with pytest.raises(ValueError, match="미확인"):
        intake.count_window(frame.drop(index=ix[0]), start)
    frame.at[ix[3], "입차기준일수록"] = False
    with pytest.raises(ValueError, match="미확인"):
        intake.count_window(frame, start)


def test_scaling_preserves_zeros_and_disjoint_joint_peaks():
    curve = np.array([0, 2, 3, 1, 3, 0] * 6)
    params = dict(
        입차탄력성=0.6, 기대로그입차배율=1.0, 최소로그입차배율=-1, 최대로그입차배율=2
    )
    for entries in [0, 20, 1000]:
        res, audit = intake.adjust(curve, entries, 10, params)
        assert audit["총량배율"] > 0 and np.array_equal(
            res == res.max(), curve == curve.max()
        )
        np.testing.assert_allclose(res / res.sum(), curve / curve.sum())
    with pytest.raises(ValueError):
        intake.adjust(curve, -1, 10, params)


def test_frozen_forecast_and_old_snapshot_give_the_same_update():
    data = model.ParkingData((2022, 2023), returning_history=True)
    ds = "2025-12-26"
    target = data.test.loc[ds]
    meta = data.meta.loc[ds]
    show = dict(
        공연일=ds,
        가수ID=target.가수ID,
        투어ID=target.투어ID,
        공연명=meta.공연명,
        시작_KST=pd.Timestamp(meta.시작).strftime("%H:%M"),
        러닝타임=target.러닝타임,
        주변행사수=int(target.주변행사수),
        공휴일=bool(target.일요일공휴일),
        기온_전날예보=target.기온_전날예보,
        강수_전날예보=target.강수_전날예보,
    )
    before = model.default_show(show)
    frozen = model.default_show({**show, "입차보정준비": True})
    np.testing.assert_array_equal(frozen["5분출차_대"], before["5분출차_대"])
    legacy = {
        k: v for k, v in before.items() if k not in ("가수ID", "투어ID", "시작_KST")
    }
    entries = intake.archive_count(pd.Timestamp(meta.시작))
    updated = intake.update_frozen(frozen, entries)
    replay = intake.update_frozen({"출차_예측": {"기본모델": legacy}}, entries, show)
    np.testing.assert_array_equal(updated["5분출차_대"], replay["5분출차_대"])
    hist = updated["보정근거"]["학습일"].split("|")
    assert not data.matches(data.train.loc[hist], target)[0].any()
    assert data.available.loc[hist].lt(pd.Timestamp("2025-12-01")).all()
    assert updated["피크구간시작_KST"] == before["피크구간시작_KST"]
    with pytest.raises(ValueError, match="다릅니다"):
        intake.update_frozen(before, entries, {**show, "투어ID": "다른 투어"})
