"""Test the incremental value of pre-start parked vehicles over the two-hour intake forecast."""

import numpy as np
import pandas as pd

from . import (
    parking_context as context,
    parking_stock as stock,
    parking_intake as intake,
)

model = stock.model
BASE = "직전2시간 입차"
PARK = "입차 + 전체 잔류"
GATE = "입차 + 전체·입차문별 잔류"
SHORT = "입차 + 24시간 전체·입차문별 잔류"
VOLUME = "24시간 잔류 총량만 적용"
METHODS = (BASE, PARK, GATE, SHORT, VOLUME)
METRICS = model.b.m.METRICS


def stock_features(observed, normal):
    """Volume ratio and change from the usual distribution across entry gates."""
    observed, normal = (
        np.asarray(observed, dtype=float),
        np.asarray(normal, dtype=float),
    )
    if (
        observed.shape != (len(stock.GATES),)
        or normal.shape != observed.shape
        or not np.isfinite([observed, normal]).all()
        or observed.min() < 0
        or normal.min() < 0
        or not np.equal(observed, np.floor(observed)).all()
    ):
        raise ValueError("입차문별 잔류 차량과 평시 평균을 확인하세요.")
    ratio = np.log2((observed.sum() + 1) / (normal.sum() + 1))
    mix = observed / (observed.sum() or 1) - normal / (normal.sum() or 1)
    return np.r_[ratio, mix]


def input_tables():
    rows = pd.read_csv(stock.OUT / "공연별_입차문잔류.csv")
    available = rows[rows.모델입력가능]
    frames = []
    for current, normal in [
        (stock.FULL, "평시수록잔류_대"),
        (stock.RECENT, "평시24시간잔류_대"),
    ]:
        values = {}
        for day, g in available.groupby("공연일"):
            g = g.set_index("입차문").loc[stock.GATES]
            values[day] = stock_features(g[current], g[normal])
        frames.append(pd.DataFrame.from_dict(values, orient="index"))
    return frames


def tilt(weights, distance):
    adjusted = weights * np.exp2(-distance)
    return adjusted / adjusted.sum()


def adjust(curve, residuals, usual, inputs, target):
    """Only the change in analogue weights alters the already intake-adjusted curve."""
    distance = np.abs(inputs[:, 0] - target[0])
    by_total = tilt(usual, distance)
    # A 20 percentage point redistribution of relative gate shares halves similarity.
    mix_distance = np.abs(inputs[:, 1:] - target[1:]).sum(axis=1) / (2 * 0.20)
    by_gate = tilt(by_total, mix_distance)
    return tuple(
        np.maximum(0, curve + (w - usual) @ residuals) for w in (by_total, by_gate)
    )


def intake_x(data, day):
    r = data.meta.loc[day]
    return intake.historical_intake(pd.Timestamp(r.시작), r.평시참조일)


def recent_curves(baseline, past_curves, usual, history_features, target_features):
    _, joint = adjust(baseline, past_curves, usual, history_features, target_features)
    if baseline.sum() == 0:
        return joint, baseline.copy()
    return joint, model.scale_to_total(baseline, joint.sum())


def analogue_weights(eligible, target, historic_entries, current_entries):
    return tilt(
        model.weights(eligible, target), np.abs(historic_entries - current_entries)
    )


def forecasts():
    data = model.ParkingData((2022, 2023), returning_history=True)
    cases = pd.concat([data.train, data.test], verify_integrity=True).sort_index()
    archive = context.archived_context()
    saved = pd.read_csv(intake.OUT / "61회_5분예측.csv").pivot(
        index="공연일", columns="종료후_분", values="시작직전출차_대"
    )
    if not saved.index.equals(cases.loc["2025":].index) or list(saved.columns) != list(
        range(0, 180, 5)
    ):
        raise ValueError("2025년 기준 예측 회차·구간 불일치")
    all_features, recent = input_tables()
    x = pd.Series({d: intake_x(data, d) for d in cases.index})
    reference = pd.DataFrame(
        {
            day: data.curves.loc[day].to_numpy() - data.background(day)
            for day in data.train.index
        }
    ).T
    audits, predictions = [], []
    for day, t in cases.iterrows():
        cutoff = min(pd.Timestamp(day), model.b.CUT)
        match, _ = data.matches(data.train, t)
        past = data.train.loc[(~match) & data.available.lt(cutoff)]
        eligible = past.loc[past.index.isin(all_features.index)]
        info = dict(
            공연일=day,
            가수ID=t.가수ID,
            투어ID=t.투어ID,
            학습마감일=str(cutoff.date()),
            기존학습회차=len(past),
            잔류학습회차=len(eligible),
            잔류학습가수=eligible.가수ID.nunique(),
            잔류학습일="|".join(eligible.index),
        )
        if past.empty:
            audits.append(dict(**info, 판정="이전 다른 가수 기준모델 없음"))
            continue
        if day in saved.index:
            baseline = saved.loc[day].to_numpy()
        else:
            hidden = context.exclude(data, t)
            end = pd.Timestamp(data.meta.at[day, "종료"])
            old, _ = context.forecasts(
                hidden,
                archive,
                day,
                t,
                data.background(day),
                context.context_for_show(archive, day, t, end),
            )
            start = pd.Timestamp(data.meta.at[day, "시작"])
            normal = intake.normal_intake(
                start, pd.to_datetime(data.meta.at[day, "평시참조일"].split("|"))
            )
            baseline, _ = intake.adjust(
                old[context.BOTH],
                intake.archive_count(start),
                normal,
                intake.fit(data, day, t),
            )
        curves = dict.fromkeys(METHODS, baseline)
        if day not in all_features.index:
            status = "잔류 관측·평시 미확인: 기존 예측 사용"
        elif len(eligible) < 2:
            status = "잔류 참조 부족: 기존 예측 사용"
        else:
            if (
                not eligible.index.intersection([day]).empty
                or data.matches(eligible, t)[0].any()
            ):
                raise ValueError(f"잔류 학습 자료 누출 {day}")
            usual = analogue_weights(
                eligible, t, x.loc[eligible.index].to_numpy(), x[day]
            )
            past_curves = reference.loc[eligible.index].to_numpy()
            curves[PARK], curves[GATE] = adjust(
                baseline,
                past_curves,
                usual,
                all_features.loc[eligible.index].to_numpy(),
                all_features.loc[day].to_numpy(),
            )
            curves[SHORT], curves[VOLUME] = recent_curves(
                baseline,
                past_curves,
                usual,
                recent.loc[eligible.index].to_numpy(),
                recent.loc[day].to_numpy(),
            )
            status = "잔류 적용"
        audits.append(dict(**info, 판정=status))
        predictions.extend(
            dict(공연일=day, 종료후_분=i * 5, **{m: c[i] for m, c in curves.items()})
            for i in range(36)
        )
    return data, pd.DataFrame(predictions), pd.DataFrame(audits)


def score(data, predictions, audit):
    december = pd.read_csv(model.e.INPUT / "검증_관측과예측.csv").pivot(
        index="공연일", columns="종료후_분", values="관측출차_대"
    )
    truth = pd.concat([data.curves, december], verify_integrity=True)
    if list(truth.columns) != list(range(0, 180, 5)):
        raise ValueError("관측 5분 구간 확인 필요")
    observed = truth.rename_axis(index="공연일", columns="종료후_분").stack()
    measured = predictions.join(
        observed.rename("관측출차_대"),
        on=["공연일", "종료후_분"],
        validate="one_to_one",
    )
    if measured.관측출차_대.isna().any():
        raise ValueError("회차별 5분 관측 누락")
    rows = []
    for day, g in predictions.groupby("공연일"):
        end = pd.Timestamp(data.meta.at[day, "종료"])
        actual = truth.loc[day].to_numpy()
        for method in METHODS:
            rows.append(
                dict(
                    공연일=day,
                    가수ID=data.meta.at[day, "가수ID"],
                    방법=method,
                    **model.b.m.score_arrays(end, actual, g[method].to_numpy()),
                )
            )
    scores = pd.DataFrame(rows).merge(
        audit[["공연일", "판정"]], on="공연일", validate="many_to_one"
    )
    baseline = pd.read_csv(intake.OUT / "공연별_오차.csv", index_col="공연일")
    check = scores[
        scores.방법.eq(BASE) & scores.공연일.str.startswith("2025")
    ].set_index("공연일")
    np.testing.assert_allclose(
        check.loc[baseline.index, METRICS],
        baseline.loc[:, ["시작직전_" + metric for metric in METRICS]],
        atol=1e-7,
        rtol=0,
    )
    summary = []
    for label, g in [
        *scores.groupby(scores.공연일.str[:4]),
        ("2025년 12월", scores[scores.공연일.str.startswith("2025-12")]),
        ("2022–2024", scores[scores.공연일.lt("2025")]),
        ("전체", scores),
    ]:
        for method, part in g.groupby("방법", sort=False):
            old = g[g.방법.eq(BASE)].set_index("공연일").loc[part.공연일]
            gain = old[METRICS].to_numpy() - part[METRICS].to_numpy()
            summary.append(
                dict(
                    기간=label,
                    방법=method,
                    회차=len(part),
                    가수수=part.가수ID.nunique(),
                    잔류비교가능회차=part.판정.eq("잔류 적용").sum(),
                    **part[METRICS].mean().to_dict(),
                    **dict(zip(["감소_" + k for k in METRICS], gain.mean(axis=0))),
                    **part.groupby("가수ID")[METRICS]
                    .mean()
                    .mean()
                    .add_prefix("가수균등_")
                    .to_dict(),
                )
            )
    return measured, scores, pd.DataFrame(summary)


def main():
    data, predictions, audit = forecasts()
    measured, scores, summary = score(data, predictions, audit)
    for df, name in [
        (measured, "회차별_5분예측"),
        (audit, "학습일과_적용범위"),
        (scores, "회차별_오차"),
        (summary, "연도별_오차"),
    ]:
        stock.save(df, name + ".csv")
    print(summary[["기간", "방법", "회차", *METRICS]].round(2).to_string(index=False))


if __name__ == "__main__":
    main()
