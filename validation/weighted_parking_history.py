"""Reweight the 2024 archive for each pre-show parking forecast; keep December for scoring."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

if __package__:
    from . import december_parking as previous
    from .nearby_egress import SEATS
else:
    import december_parking as previous
    from nearby_egress import SEATS


SEAT_CAPACITY = {**SEATS, "뮤즈라이브": 237}
OUT = previous.OUT / "유사공연_가중학습"
FEATURES = previous.BASE
METRICS = previous.m.METRICS
BASELINE, POOLED, LOCAL = previous.REG25, previous.REG24, "2024 유사공연 가중"
MATCHED = "같은 2024 후보·유사도 미적용"
# Half-weight distances, chosen before scoring. Wider seat scales correspond to larger halls.
OPTIONS = [(30, 1184), (60, 2452), (120, 5003)]


def venue_sizes(notices, dates):
    announced = notices[
        notices.전날까지등록.eq("1") & ~notices.장소.str.contains("KSPO DOME")
    ]
    by_date = {date: group for date, group in announced.groupby("날짜")}
    rows = []
    for date in dates:
        group = by_date.get(date, announced.iloc[:0])
        venues = sorted(
            {part.strip() for name in group.장소 for part in name.split("|")}
        )
        known = sum(SEAT_CAPACITY[v] for v in venues if v in SEAT_CAPACITY)
        unknown = [v for v in venues if v not in SEAT_CAPACITY]
        rows.append(
            dict(
                공연일=date,
                주변장소="|".join(venues),
                규모미확인장소="|".join(unknown),
                확인좌석합=known,
                비교용좌석수=np.nan if unknown else known,
                주변공지ID="|".join(group.행사ID),
                주변공지출처="|".join(group.출처),
            )
        )
    return pd.DataFrame(rows).set_index("공연일")


def artist_weights(frame):
    weights = 1 / frame.groupby("가수ID").가수ID.transform("size").astype(float)
    return weights * (len(weights) / weights.sum())


def training_weights(history, target, option):
    # Keep all 2025 observations at their baseline weight, including concerts with unknown nearby size.
    recent = history[history.index.str.startswith("2025-")]
    base = artist_weights(recent)
    audit = pd.DataFrame({"가수균형가중치": base, "유사도": 1.0, "학습가중치": base})
    if option is None:
        return audit
    older = history[history.index.str.startswith("2024-")]
    known = older.비교용좌석수.notna()
    clock_gap = abs(older.종료시 - target.종료시) % 24
    minutes = np.minimum(clock_gap, 24 - clock_gap) * 60
    seats = abs(older.비교용좌석수 - target.비교용좌석수)
    time_half, seat_half = option
    similarity = (2.0 ** (-minutes / time_half - seats / seat_half)).fillna(0)
    artist = pd.Series(0.0, index=older.index)
    if known.any():
        artist.loc[known] = artist_weights(older[known])
    old = pd.DataFrame(
        {
            "가수균형가중치": artist,
            "종료차이_분": minutes,
            "좌석차이": seats,
            "유사도": similarity,
            "학습가중치": artist * similarity,
        }
    )
    return pd.concat([audit, old]).sort_index()


def fit_target(history, residuals, target, normal, option):
    weights = training_weights(history, target, option)
    used = weights[weights.학습가중치.gt(0)]
    model = previous.fit_weighted_ridge(
        history.loc[used.index, FEATURES].to_numpy(),
        residuals.loc[used.index].to_numpy(),
        used.학습가중치.to_numpy(),
        FEATURES,
    )
    return previous.ridge_curve(model, target, normal), model, weights


def check_inputs(train, test, meta):
    if train.index.has_duplicates or test.index.has_duplicates:
        raise ValueError("공연 날짜 중복")
    if (train.index >= "2025-12-01").any() or not test.index.str.startswith(
        "2025-12-"
    ).all():
        raise ValueError("학습·검증 날짜 중복")
    if (
        not meta.loc[train.index, "판정"].eq("학습").all()
        or not meta.loc[test.index, "판정"].eq("검증").all()
    ):
        raise ValueError("원본 학습·검증 판정 불일치")
    for key in ["가수ID", "투어ID"]:
        if (
            set(train[key]) & set(test[key])
            or train[key].isna().any()
            or test[key].isna().any()
            or not train[key].equals(meta.loc[train.index, key])
            or not test[key].equals(meta.loc[test.index, key])
        ):
            raise ValueError("가수·투어 분리 확인 필요")


def select_bandwidth(train, actual, normal):
    residuals = actual - normal
    observed_until = pd.to_datetime(train.index) + pd.to_timedelta(
        train.종료시 + 3, unit="h"
    )
    rows = []
    for day, target in train.loc["2025-07-01":].iterrows():
        past = train[
            (observed_until <= pd.Timestamp(day) - pd.Timedelta(days=1))
            & train.가수ID.ne(target.가수ID)
            & train.투어ID.ne(target.투어ID)
        ]
        recent = past.index[past.index.str.startswith("2025-")]
        late = actual.loc[recent].idxmax(axis=1).quantile(0.75)
        for option in [None, *OPTIONS]:
            pred, _, _ = fit_target(
                past, residuals, target, normal.loc[day].to_numpy(), option
            )
            # Only the relative times and counts are used in the selection objective.
            scores = previous.m.score_arrays(
                pd.Timestamp(day), actual.loc[day].to_numpy(), pred
            )
            rows.append(
                {
                    "공연일": day,
                    "가수ID": target.가수ID,
                    "방법": BASELINE if option is None else str(option),
                    "늦은피크": actual.loc[day].idxmax() >= late,
                    **{k: scores[k] for k in METRICS},
                }
            )
    results = pd.DataFrame(rows)

    def errors(g):
        main = g.groupby("가수ID")[METRICS].mean().mean()
        tail = g[g.늦은피크].groupby("가수ID")[METRICS[0]].mean().mean()
        return pd.concat([main, pd.Series({"늦은피크오차_분": tail})])

    summary = pd.DataFrame({k: errors(g) for k, g in results.groupby("방법")}).T
    summary["선택점수"] = summary.div(summary.loc[BASELINE]).mean(axis=1, skipna=False)
    if not np.isfinite(summary.선택점수).all():
        raise ValueError("내부 검증 지표 미확인")
    best = min(OPTIONS, key=lambda opt: summary.at[str(opt), "선택점수"])
    summary.index.name = "반감거리_분_좌석"
    return best, summary, results


def predict(inputs, out):
    out.mkdir(parents=True, exist_ok=True)

    def read(name):
        return pd.read_csv(inputs / name, index_col="공연일")

    train, test = (
        read(name)[["가수ID", "투어ID", *FEATURES]].sort_index()
        for name in ["공연별_학습입력.csv", "공연별_검증입력.csv"]
    )
    meta = read("전체공연_학습판정.csv")
    check_inputs(train, test, meta)
    sizes = venue_sizes(
        pd.read_csv(
            inputs / "공원_공식일정_2024_2025.csv.gz", dtype=str, keep_default_na=False
        ),
        train.index.union(test.index),
    )
    sizes.to_csv(out / "주변행사_규모근거.csv", encoding="utf-8-sig")
    train, test = (f.join(sizes[["비교용좌석수"]]) for f in (train, test))
    curves = pd.read_csv(inputs / "학습용_5분곡선.csv")
    actual, normal = (
        curves.pivot(index="공연일", columns="종료후_분", values=c).sort_index()
        for c in ["출차_대", "평시_대"]
    )
    if (
        not actual.index.equals(train.index)
        or list(actual.columns) != list(range(0, 180, 5))
        or actual.isna().any().any()
        or normal.isna().any().any()
    ):
        raise ValueError("학습 곡선 확인 필요")
    best, selection, internal = select_bandwidth(train, actual, normal)
    selection.to_csv(out / "가중치_선정.csv", encoding="utf-8-sig")
    internal.to_csv(out / "가중치_선정_회차별.csv", index=False, encoding="utf-8-sig")
    late = float(
        actual.loc[train.index.str.startswith("2025-")].idxmax(axis=1).quantile(0.75)
    )
    old_predictions = (
        pd.read_csv(inputs / "검증_예측곡선.csv")
        .set_index(["공연일", "종료후_분"])
        .sort_index()
    )
    # December observations are opened only by score(). Background is reconstructed on pre-cutoff dates.
    traffic = pd.read_csv(
        inputs / "차량_5분_2024_2025.csv.gz", index_col=0, parse_dates=True
    ).loc[lambda df: df.index < previous.CUT]
    preds, audits, models = [], [], {}
    for day, target in test.iterrows():
        row = meta.loc[day]
        end = pd.Timestamp(row.종료)
        refs = pd.to_datetime(row.평시참조일.split("|"))
        offsets = pd.date_range(end, periods=36, freq="5min") - pd.Timestamp(day)
        series = [traffic.loc[ref + offsets, "출차"].to_numpy() for ref in refs]
        background = np.mean(series, axis=0)
        base, _, _ = fit_target(train, actual - normal, target, background, None)
        matched, _, _ = fit_target(
            train, actual - normal, target, background, (np.inf, np.inf)
        )
        pred, model, weight = fit_target(
            train, actual - normal, target, background, best
        )
        old = old_predictions.loc[day]
        np.testing.assert_allclose(base, old[BASELINE], atol=1e-7, rtol=0)
        np.testing.assert_allclose(background.sum(), target.평시출차, atol=1e-7, rtol=0)
        models[day] = model
        preds.append(
            pd.DataFrame(
                {
                    "공연일": day,
                    "종료후_분": old.index,
                    "구간시작_KST": end + pd.to_timedelta(old.index, unit="min"),
                    BASELINE: base,
                    POOLED: old[POOLED].to_numpy(),
                    MATCHED: matched,
                    LOCAL: pred,
                }
            )
        )
        w = weight.join(train[["가수ID", "투어ID", "비교용좌석수", "종료시"]])
        audits.append(w.rename_axis("학습공연일").reset_index().assign(검증공연일=day))
    pd.concat(preds).to_csv(out / "5분_예측.csv", encoding="utf-8-sig", index=False)
    pd.concat(audits).to_csv(
        out / "공연별_학습가중치.csv", encoding="utf-8-sig", index=False
    )
    (out / "가중모델.json").write_text(
        json.dumps(
            {"반감거리": best, "늦은피크_분": late, "회차별모델": models},
            ensure_ascii=False,
            allow_nan=False,
        ),
        encoding="utf-8",
    )
    return late


def score(inputs, out, late):
    pred = pd.read_csv(out / "5분_예측.csv")
    obs = pd.read_csv(
        inputs / "검증_관측과예측.csv", usecols=["공연일", "종료후_분", "관측출차_대"]
    )
    rows = pred.merge(
        obs,
        on=["공연일", "종료후_분"],
        how="outer",
        validate="one_to_one",
        indicator=True,
    )
    if len(rows) != 432 or not rows._merge.eq("both").all():
        raise ValueError("12월 12회차 432개 구간 불일치")
    rows.drop(columns="_merge").to_csv(
        out / "5분_관측과예측.csv", index=False, encoding="utf-8-sig"
    )
    calendar = pd.read_csv(inputs / "동결_12월검증목록.csv").set_index("공연일")
    scores = []
    for day, g in rows.groupby("공연일"):
        g = g.sort_values("종료후_분")
        if g.종료후_분.tolist() != list(range(0, 180, 5)):
            raise ValueError(day)
        r = calendar.loc[day]
        actual = g.관측출차_대.to_numpy()
        for name in (BASELINE, POOLED, MATCHED, LOCAL):
            metrics = previous.m.score_arrays(
                pd.Timestamp(r.종료), actual, g[name].to_numpy()
            )
            scores.append(
                {
                    "공연일": day,
                    "가수": r.가수,
                    "종료근거": r.종료근거,
                    "방법": name,
                    "관측피크_경과분": int(np.argmax(actual)) * 5,
                    **metrics,
                }
            )
    scores = pd.DataFrame(scores)
    scores.to_csv(out / "공연별_성능.csv", index=False, encoding="utf-8-sig")
    primary = scores[scores.종료근거.ne(previous.ASSUMED)]
    summaries = []
    for label, subset in [
        ("공지종료", primary),
        ("공지종료_늦은피크", primary[primary.관측피크_경과분 >= late]),
        ("성시경", primary[primary.가수.eq("성시경")]),
        ("DAY6_가정", scores[scores.종료근거.eq(previous.ASSUMED)]),
        ("12일_가정포함", scores),
    ]:
        for method, g in subset.groupby("방법"):
            for weighting, values in [
                ("공연일", g[METRICS]),
                ("가수", g.groupby("가수")[METRICS].mean()),
            ]:
                summaries.append(
                    dict(
                        평가=label,
                        가중=weighting,
                        방법=method,
                        공연일수=len(g),
                        가수수=g.가수.nunique(),
                        **values.mean().to_dict(),
                    )
                )
    pd.DataFrame(summaries).to_csv(
        out / "비교요약.csv", index=False, encoding="utf-8-sig"
    )


def plot_sung(out):
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt, font_manager

    for family in (
        "Apple SD Gothic Neo",
        "Noto Sans CJK KR",
        "Malgun Gothic",
        "NanumGothic",
    ):
        if any(f.name == family for f in font_manager.fontManager.ttflist):
            plt.rcParams["font.family"] = family
            break
    scores = pd.read_csv(out / "공연별_성능.csv")
    days = scores[scores.가수.eq("성시경") & scores.방법.eq(LOCAL)].set_index("공연일")
    curves = pd.read_csv(out / "5분_관측과예측.csv")
    cols = [
        ("관측출차_대", "실제 출차", "#182b38", "-"),
        (BASELINE, "2025년 단독", "#996422", "--"),
        (LOCAL, "2024년 유사 공연 가중", "#007b87", "-"),
    ]
    fig, axes = plt.subplots(2, 2, figsize=(10, 6), sharex=True, sharey=True)
    for ax, (day, row) in zip(axes.flat, days.iterrows(), strict=True):
        g = curves[curves.공연일.eq(day)].sort_values("종료후_분")
        for col, label, color, style in cols:
            ax.stairs(
                g[col],
                np.arange(0, 181, 5),
                baseline=None,
                label=label,
                color=color,
                linestyle=style,
                linewidth=2 if col == "관측출차_대" else 1.5,
            )
        ax.set_title(
            f"{day[5:].replace('-', '/')}   실제 피크 {row.관측피크_KST.split('~')[0]}  ·  가중 예측 {row.예측피크_KST.split('~')[0]}",
            loc="left",
            fontsize=11,
        )
        ax.set_xticks([0, 30, 60, 90, 120, 150, 180])
        ax.set_xlim(0, 180)
        ax.grid(axis="y", alpha=0.2)
        ax.spines[["right", "top"]].set_visible(False)
    axes[0, 0].set_ylim(bottom=0)
    fig.subplots_adjust(
        top=0.81, bottom=0.13, left=0.09, right=0.98, hspace=0.35, wspace=0.13
    )
    fig.suptitle(
        "2025년 12월 성시경 공연 4회차의 출차 피크",
        x=0.09,
        y=0.98,
        ha="left",
        fontsize=17,
    )
    fig.legend(
        *axes[0, 0].get_legend_handles_labels(),
        loc="upper left",
        bbox_to_anchor=(0.08, 0.925),
        ncol=3,
        frameon=False,
    )
    fig.supxlabel("공연 예정 종료 후 경과 시간 (분)", y=0.025, fontsize=11)
    fig.supylabel("5분당 출차 대수 (대)", x=0.014, fontsize=11)
    fig.savefig(out / "성시경_출차곡선.png", dpi=170, facecolor="white")
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, default=previous.OUT)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    threshold = predict(args.inputs, args.out)
    score(args.inputs, args.out, threshold)
    plot_sung(args.out)
