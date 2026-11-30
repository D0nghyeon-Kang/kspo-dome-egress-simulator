"""Backtest a 2025-only parking curve calibrated with independently sourced encore end times."""

import json
from functools import lru_cache

import numpy as np
import pandas as pd

if __package__:
    from . import december_parking as base, weighted_parking_history as history
else:
    import december_parking as base
    import weighted_parking_history as history

INPUT = base.OUT
RAW = base.eb.ROOT / "data/raw/kopis_v1"
OUT = INPUT / "앵콜종료_보정"
BASE = "기존 2025"
ALIGNED = "앵콜 정렬"
SHIFT = "단순 지연"
REPLAY = "종료 확인 후 재계산"
METHODS = [BASE, ALIGNED, SHIFT, REPLAY]
METRICS = base.m.METRICS
STEP = pd.Timedelta(minutes=5)


def write(frame, name):
    frame.to_csv(OUT / name, index=False, encoding="utf-8-sig")


def clocks(evidence, meta):
    joined = evidence.set_index("공연일").join(
        meta[["가수ID", "투어ID", "시작", "종료", "출처"]],
        rsuffix="_일정",
        validate="one_to_one",
    )
    if not joined.가수ID.equals(joined.가수ID_일정):
        raise ValueError("종료 후기와 달력의 가수 불일치")
    finish = pd.to_datetime(
        joined.index.to_series() + " " + joined.종료시각기록, format="%Y-%m-%d %H:%M"
    )
    finish = finish.where(
        ~finish.lt(pd.to_datetime(joined.시작)), finish + pd.Timedelta(days=1)
    )
    if "관람소요_분" in joined:
        estimate = pd.to_datetime(joined.시작) + pd.to_timedelta(
            joined.관람소요_분, unit="min"
        )
        finish = finish.fillna(estimate)
    joined["비교용종료_KST"] = finish
    joined["공지대비지연_분"] = (
        finish - pd.to_datetime(joined.종료)
    ).dt.total_seconds() / 60
    return joined.drop(columns="가수ID_일정")


def observed_window(traffic, start):
    # Counts in off-grid intervals are proportional overlaps of adjacent five-minute bins.
    left = start.floor("5min")
    part = (start - left) / STEP
    grid = pd.date_range(left, periods=36 + int(part > 0), freq=STEP)
    data = traffic.reindex(grid)
    if data.isna().any().any() or not data.입차기준일수록.all():
        raise ValueError(f"출차 수록 범위 불완전 {start}")
    counts = data.출차.to_numpy(dtype=float)
    return counts if part == 0 else (1 - part) * counts[:-1] + part * counts[1:]


def rolling_check(train, evidence, meta, window, background, residual):
    """Replay pre-December decision dates, with no earlier sessions by the target artist/tour."""
    complete = pd.to_datetime(meta.loc[train.index, "종료"]) + pd.Timedelta(hours=3)
    # A revision dated in UTC is conservatively available after that entire UTC day.
    published = (
        (pd.to_datetime(evidence.최종수정일_UTC, utc=True) + pd.Timedelta(days=1))
        .dt.tz_convert("Asia/Seoul")
        .dt.tz_localize(None)
    )
    scores = []
    for day, target in train.iterrows():
        cutoff = pd.Timestamp(day)
        past = train[
            complete.lt(cutoff)
            & train.가수ID.ne(target.가수ID)
            & train.투어ID.ne(target.투어ID)
        ]
        sources = evidence[evidence.index.isin(past.index) & published.lt(cutoff)]
        medians = sources.groupby("가수ID").공지대비지연_분.median()
        if len(medians) < 2 or len(past) < 12:
            continue
        delay = float(medians.median())
        shifts = sources.공지대비지연_분.reindex(past.index).fillna(delay)
        end = pd.Timestamp(meta.at[day, "종료"])
        for name, offsets in [
            (BASE, np.zeros(len(past))),
            (SHIFT, np.full(len(past), -delay)),
            (ALIGNED, shifts - delay),
        ]:
            y = np.stack(
                [residual(ds, s) for ds, s in zip(past.index, offsets, strict=True)]
            )
            model = base.fit_weighted_ridge(
                past[base.BASE].to_numpy(),
                y,
                history.artist_weights(past).to_numpy(),
                base.BASE,
            )
            pred = base.ridge_curve(model, target, background(day, 0))
            scores.append(
                dict(
                    공연일=day,
                    가수ID=target.가수ID,
                    방법=name,
                    학습일수=len(past),
                    지연근거가수=len(medians),
                    적용지연_분=delay,
                    **base.m.score_arrays(end, window(end), pred),
                )
            )
    write(pd.DataFrame(scores), "12월이전_미학습가수_재검증.csv")


def run():
    OUT.mkdir(exist_ok=True)
    meta = pd.read_csv(INPUT / "전체공연_학습판정.csv", index_col="공연일")
    train = pd.read_csv(INPUT / "공연별_학습입력.csv", index_col="공연일").sort_index()
    train = train.loc["2025-01-01":"2025-11-30"]
    test = pd.read_csv(INPUT / "공연별_검증입력.csv", index_col="공연일").sort_index()
    history.check_inputs(train, test, meta)

    evidence = clocks(pd.read_csv(RAW / "encore_clocks_predec_2025.csv"), meta)
    available = pd.to_datetime(evidence.최종수정일_UTC, utc=True) + pd.Timedelta(
        days=1
    ) <= base.CUT.tz_localize("Asia/Seoul")
    known = evidence.loc[available & evidence.index.isin(train.index)]
    if known.empty or known.공지대비지연_분.isna().any():
        raise ValueError("공연 전 확보 가능한 종료 기록 확인 필요")
    artist_medians = known.groupby("가수ID").공지대비지연_분.median()
    delay = float(artist_medians.median())
    evidence["사용"] = np.where(
        evidence.index.isin(known.index), "지연 학습", "12월 이전 시각 기재 미검증"
    )
    evidence["근거종류"] = "앵콜 수록 세트리스트와 공연 종료 시각"
    shifts = known.공지대비지연_분.reindex(train.index).fillna(delay)
    write(
        train[["가수ID", "투어ID"]]
        .assign(학습정렬용지연_분=shifts, 종료기록있음=train.index.isin(known.index))
        .reset_index(),
        "학습일_적용지연.csv",
    )

    traffic = pd.read_csv(
        INPUT / "차량_5분_2024_2025.csv.gz",
        index_col=0,
        parse_dates=True,
        usecols=["시각_KST", "출차", "입차기준일수록"],
    )
    traffic = traffic.loc[(traffic.index.year == 2025) & (traffic.index < base.CUT)]

    @lru_cache(maxsize=8192)
    def window(start):
        return observed_window(traffic, start)

    @lru_cache(maxsize=2048)
    def background(day, shift):
        event = meta.loc[day]
        refs = pd.to_datetime(event.평시참조일.split("|"))
        if any(ref >= min(pd.Timestamp(day), base.CUT) for ref in refs):
            raise ValueError(f"평시 참조일 범위 {day}")
        clock_offset = (
            pd.Timestamp(event.종료) - pd.Timestamp(day) + pd.Timedelta(minutes=shift)
        )
        return np.mean([window(ref + clock_offset) for ref in refs], axis=0)

    @lru_cache(maxsize=2048)
    def residual(day, shift):
        start = pd.Timestamp(meta.at[day, "종료"]) + pd.Timedelta(minutes=shift)
        return window(start) - background(day, shift)

    X = train[base.BASE].to_numpy()
    weights = history.artist_weights(train).to_numpy()

    @lru_cache(maxsize=32)
    def fit(target_delay, align_training):
        day_shifts = shifts if align_training else pd.Series(0.0, index=train.index)
        Y = np.stack(
            [
                residual(day, overrun - target_delay)
                for day, overrun in day_shifts.items()
            ]
        )
        return base.fit_weighted_ridge(X, Y, weights, base.BASE)

    original = pd.read_csv(INPUT / "검증_예측곡선.csv").sort_values(
        ["공연일", "종료후_분"]
    )
    plan = original[["공연일", "가수ID", "종료후_분", "구간시작_KST"]].copy()

    def predict_one(day, model):
        return base.ridge_curve(model, test.loc[day], background(day, 0))

    models = {
        BASE: fit(0.0, False),
        ALIGNED: fit(delay, True),
        SHIFT: fit(delay, False),
    }
    for name, model in models.items():
        plan[name] = np.concatenate([predict_one(day, model) for day in test.index])
    if len(plan) != 432 or list(plan.공연일.unique()) != list(test.index):
        raise ValueError("기존 12월 검증 대상과 예측이 다름")
    np.testing.assert_allclose(plan[BASE], original[base.REG25], rtol=0, atol=1e-8)
    write(plan, "5분_사전예측.csv")
    (OUT / "사전예측_모델.json").write_text(
        json.dumps(
            {
                "가수별_지연중앙값_분": artist_medians.to_dict(),
                "적용지연_분": delay,
                "models": models,
            },
            ensure_ascii=False,
            allow_nan=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    rolling_check(train, evidence, meta, window, background, residual)

    # Holdout end reports are used only after prospective forecasts have been written.
    december = clocks(pd.read_csv(RAW / "encore_evidence_december_2025.csv"), meta)
    if set(december.index) != set(test.index):
        raise ValueError("12월 근거표 누락")
    december["사용"] = np.where(december.비교용종료_KST.notna(), "사후 진단", "미확인")
    write(pd.concat([evidence, december]).reset_index(), "회차별_종료근거.csv")
    plan[REPLAY] = np.nan
    for day, overrun in december.공지대비지연_분.dropna().items():
        plan.loc[plan.공연일.eq(day), REPLAY] = predict_one(day, fit(overrun, True))

    obs = pd.read_csv(
        INPUT / "검증_관측과예측.csv", usecols=["공연일", "종료후_분", "관측출차_대"]
    )
    rows = plan.merge(
        obs,
        on=["공연일", "종료후_분"],
        how="outer",
        indicator=True,
        validate="one_to_one",
    )
    if len(rows) != 432 or not rows._merge.eq("both").all():
        raise ValueError("관측과 예측 구간 불일치")
    write(rows.drop(columns="_merge"), "5분_관측과예측.csv")
    late = float(
        np.quantile(
            [
                5 * np.argmax(window(pd.Timestamp(meta.at[day, "종료"])))
                for day in train.index
            ],
            0.75,
        )
    )
    scores, summaries = [], []
    for day, group in rows.groupby("공연일"):
        group = group.sort_values("종료후_분")
        if group.종료후_분.tolist() != list(range(0, 180, 5)):
            raise ValueError(day)
        event = meta.loc[day]
        actual = group.관측출차_대.to_numpy()
        for name in METHODS:
            if group[name].isna().all() and name == REPLAY:
                continue
            if group[name].isna().any():
                raise ValueError(f"{day} {name} 예측 누락")
            scores.append(
                dict(
                    공연일=day,
                    가수=event.가수,
                    방법=name,
                    종료근거=event.종료근거,
                    실제종료근거=december.at[day, "근거종류"],
                    관측피크경과_분=5 * int(np.argmax(actual)),
                    **base.m.score_arrays(
                        pd.Timestamp(event.종료), actual, group[name].to_numpy()
                    ),
                )
            )
    scores = pd.DataFrame(scores)
    write(scores, "공연별_성능.csv")
    primary = scores[scores.종료근거.ne(base.ASSUMED)]
    for label, sub, paired in [
        ("공지종료", primary, False),
        ("공지종료_늦은피크", primary[primary.관측피크경과_분.ge(late)], False),
        ("성시경", primary[primary.가수.eq("성시경")], False),
        ("12일_가정포함", scores, False),
        ("DAY6_가정", scores[scores.종료근거.eq(base.ASSUMED)], False),
        ("사후_관람자시각", primary[primary.실제종료근거.eq("관람자 시각")], True),
        ("사후_소요시간환산", primary[primary.실제종료근거.eq("소요시간 환산")], True),
    ]:
        if not paired:
            sub = sub[sub.방법.ne(REPLAY)]
        for name, group in sub.groupby("방법"):
            for weighting, values in [
                ("공연일", group[METRICS]),
                ("가수", group.groupby("가수")[METRICS].mean()),
            ]:
                summaries.append(
                    dict(
                        평가=label,
                        가중=weighting,
                        방법=name,
                        공연일수=len(group),
                        가수수=group.가수.nunique(),
                        **values.mean().to_dict(),
                    )
                )
    write(pd.DataFrame(summaries), "비교요약.csv")
    print(
        "학습",
        len(train),
        "회",
        len(known),
        "개 시각",
        artist_medians.to_dict(),
        "보정",
        delay,
        "늦은 피크 기준",
        late,
    )
    return rows, december


def plot_sung(rows, december):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import dates as mdates, font_manager
    from matplotlib.lines import Line2D

    for family in [
        "Apple SD Gothic Neo",
        "Noto Sans CJK KR",
        "Malgun Gothic",
        "NanumGothic",
    ]:
        if any(f.name == family for f in font_manager.fontManager.ttflist):
            plt.rcParams["font.family"] = family
            break
    fig, axes = plt.subplots(2, 2, figsize=(10, 6.4), sharey=True)
    styles = [
        ("관측출차_대", "실제 출차", "#23354b", "-", 2.2),
        (BASE, "기존 예측", "#92715e", "--", 1.6),
        (SHIFT, "27.5분 지연 보정", "#007976", "-", 1.9),
    ]
    for ax, (day, g) in zip(
        axes.flat, rows[rows.가수ID.eq("성시경")].groupby("공연일"), strict=True
    ):
        x = pd.to_datetime(g.구간시작_KST).tolist()
        edges = x + [x[-1] + STEP]
        for column, label, color, line, width in styles:
            ax.stairs(
                g[column],
                edges,
                baseline=None,
                color=color,
                linestyle=line,
                linewidth=width,
                label=label,
            )
        evidence = december.loc[day]
        end = evidence.비교용종료_KST
        sub = "종료 시각 미확인"
        if pd.notna(end):
            ax.axvline(end, color="#714e84", lw=1.4, ls=":")
            sub = (
                "소요시간 환산"
                if evidence.근거종류 == "소요시간 환산"
                else "관람자 기록"
            ) + end.strftime(" 약 %H:%M")
        ax.set_title(f"{day[5:].replace('-', '/')}    {sub}", loc="left", fontsize=12)
        ax.set_xlim(edges[0], edges[-1])
        ax.xaxis.set_major_locator(mdates.MinuteLocator(byminute=[0, 30]))
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
        ax.tick_params(labelsize=8)
        ax.grid(axis="y", alpha=0.2)
        ax.spines[["right", "top"]].set_visible(False)
    ymax = rows.loc[rows.가수ID.eq("성시경"), [s[0] for s in styles]].max().max()
    axes[0, 0].set_ylim(0, ymax * 1.07)
    fig.suptitle(
        "성시경 연말 공연의 실제 출차와 공연 전 예측",
        x=0.085,
        y=0.985,
        ha="left",
        size=18,
        weight="bold",
    )
    handles, labels = axes[0, 0].get_legend_handles_labels()
    fig.legend(
        handles + [Line2D([], [], color="#714e84", ls=":")],
        labels + ["앵콜 포함 종료 근거"],
        loc="upper left",
        bbox_to_anchor=(0.075, 0.935),
        ncols=4,
        frameon=False,
    )
    fig.supylabel("올림픽공원 전체 출차 (대 / 5분)", x=0.018, size=11)
    fig.supxlabel("한국 시각", y=0.017, size=11)
    fig.subplots_adjust(
        left=0.085, right=0.98, top=0.80, bottom=0.115, hspace=0.44, wspace=0.14
    )
    fig.savefig(OUT / "성시경_4회차_출차.png", dpi=165, facecolor="white")
    plt.close(fig)


if __name__ == "__main__":
    plot_sung(*run())
