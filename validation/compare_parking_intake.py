"""Paired artist/tour-held-out replay of the day-ahead and pre-start parking forecasts."""

import numpy as np
import pandas as pd

from . import (
    parking_context as context,
    parking_intake as intake,
    select_encore as model,
)

PEAK, BINS, TOTAL = model.b.m.METRICS
BEFORE, AFTER = "전날", "시작직전"


def save(frame, name):
    frame.to_csv(intake.OUT / name, index=False, encoding="utf-8-sig")


def summarize(group):
    out = dict(회차=group.공연일.nunique(), 가수수=group.가수.nunique())
    for metric in (TOTAL, BINS, PEAK):
        before, after = (group[f"{label}_{metric}"].mean() for label in (BEFORE, AFTER))
        out.update(
            {
                f"전날_{metric}": before,
                f"시작직전_{metric}": after,
                f"감소_{metric}": before - after,
            }
        )
    return out


def tables(scores):
    periods, artists = [], []
    for label, group in [
        ("전체", scores),
        ("1–11월", scores[scores.공연일.lt("2025-12")]),
        ("12월", scores[scores.공연일.ge("2025-12")]),
    ]:
        daily = summarize(group)
        periods.append(dict(기간=label, 평균방식="회차별 동일 비중", **daily))
        per_artist = pd.DataFrame(
            [
                dict(기간=label, 가수=name, **summarize(frame))
                for name, frame in group.groupby("가수")
            ]
        )
        artists.extend(per_artist.to_dict("records"))
        means = per_artist[daily.keys()].mean().to_dict()
        means.update(회차=daily["회차"], 가수수=daily["가수수"])
        periods.append(dict(기간=label, 평균방식="가수별 동일 비중", **means))
    return pd.DataFrame(periods), pd.DataFrame(artists)


def main():
    intake.OUT.mkdir(parents=True, exist_ok=True)
    data = model.ParkingData((2022, 2023), returning_history=True)
    days = pd.concat(
        [data.train.loc["2025":], data.test], verify_integrity=True
    ).sort_index()
    frozen = pd.read_csv(context.OUT / "미학습가수_사전예측.csv").pivot(
        index="공연일", columns="종료후_분", values=context.BOTH
    )
    assert days.index.equals(frozen.index) and frozen.shape == (61, 36)
    assert frozen.columns.tolist() == list(range(0, 180, 5))
    arrived = pd.concat(
        [
            pd.read_csv(model.e.INPUT / name, index_col="공연일")[model.b.NOW[0]]
            for name in ("공연별_학습입력.csv", "공연별_검증입력.csv")
        ],
        verify_integrity=True,
    )
    # The source forecast used a strict held-artist split; validate both its curve and its encore records.
    original = pd.read_csv(context.OUT / "학습근거.csv", index_col="공연일").fillna("")
    audits, curves = [], []
    for ds, target in days.iterrows():
        cutoff = min(pd.Timestamp(ds), model.b.CUT)

        def check_dates(field, frame):
            dates = original.at[ds, field].split("|") if original.at[ds, field] else []
            related, _ = data.matches(frame.loc[dates], target)
            assert not related.any()
            return dates

        for field in ("학습일", "추가변수_참조일"):
            assert data.available.loc[check_dates(field, data.train)].lt(cutoff).all()
        evidence = check_dates("종료근거일", data.end_records)
        assert data.end_records.loc[evidence, "사용가능일"].lt(str(cutoff.date())).all()
        assert not original.at[ds, "직접참조일"]
        row = data.meta.loc[ds]
        start = pd.Timestamp(row.시작)
        refs = pd.to_datetime(row.평시참조일.split("|"))
        fit = intake.prepare(data, ds, target, start, refs)
        training_dates = fit["학습일"].split("|")
        assert data.available.loc[training_dates].lt(cutoff).all()
        assert not data.matches(data.train.loc[training_dates], target)[0].any()
        before = frozen.loc[ds].to_numpy()
        after, audit = intake.adjust(
            before, intake.archive_count(start), fit["평시2시간입차_대"], fit
        )
        np.testing.assert_allclose(
            audit["로그입차배율"], arrived.loc[ds], rtol=0, atol=1e-10
        )
        np.testing.assert_allclose(
            after / after.sum(), before / before.sum(), rtol=0, atol=1e-14
        )
        assert model.b.m.peaks(after) == model.b.m.peaks(before)
        curves.extend(
            dict(공연일=ds, 종료후_분=i * 5, 전날출차_대=a, 시작직전출차_대=b)
            for i, (a, b) in enumerate(zip(before, after, strict=True))
        )
        audits.append(
            dict(
                공연일=ds,
                입차시작_KST=str(start - intake.WINDOW),
                입차끝_미포함_KST=str(start),
                **fit,
                **audit,
            )
        )
    pred = pd.DataFrame(curves)
    save(pred, "61회_5분예측.csv")
    save(pd.DataFrame(audits), "입차와_학습근거.csv")
    # Read held-out observations after freezing every updated prediction.
    dec = pd.read_csv(model.e.INPUT / "검증_관측과예측.csv").pivot(
        index="공연일", columns="종료후_분", values="관측출차_대"
    )
    truth = pd.concat(
        [data.curves.loc[days.index.difference(dec.index)], dec], verify_integrity=True
    ).sort_index()
    assert truth.index.equals(days.index) and truth.columns.equals(frozen.columns)
    assert np.isfinite(truth).all().all()
    previous = (
        pd.read_csv(context.OUT / "회차별_오차.csv")
        .query("방법 == @context.BOTH")
        .set_index("공연일")
    )
    scores = []
    for ds, frame in pred.groupby("공연일"):
        end = pd.Timestamp(data.meta.at[ds, "종료"])
        actual = truth.loc[ds].to_numpy()
        row = dict(
            공연일=ds,
            가수=days.at[ds, "가수ID"],
            투어=days.at[ds, "투어ID"],
            관측3시간_대=int(actual.sum()),
        )
        for label in (BEFORE, AFTER):
            curve = frame[f"{label}출차_대"].to_numpy()
            score = model.b.m.score_arrays(end, actual, curve)
            if label == BEFORE:
                np.testing.assert_allclose(
                    [score[k] for k in model.b.m.METRICS],
                    previous.loc[ds, model.b.m.METRICS].to_numpy(dtype=float),
                    atol=1e-7,
                )
            row[f"{label}_3시간예측_대"] = curve.sum()
            row[f"{label}_피크_KST"] = score["예측피크_KST"]
            row.update({f"{label}_{k}": score[k] for k in model.b.m.METRICS})
        row["관측피크_KST"] = score["관측피크_KST"]
        scores.append(row)
    scores = pd.DataFrame(scores)
    summary, artists = tables(scores)
    save(scores, "공연별_오차.csv")
    save(artists, "가수별_평균.csv")
    save(summary, "기간별_성능.csv")
    print(summary.round(2).to_string(index=False))


if __name__ == "__main__":
    main()
