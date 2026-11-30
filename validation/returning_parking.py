"""Replay December with previous-year performances of the same artist or tour."""

import numpy as np
import pandas as pd

from . import early_parking_shows as early
from . import select_encore as m

OUT = m.RETURNING
STRICT = "가수·투어 제외"
POOL = "이전 연도 허용"
DIRECT = "이전 연도 허용·가수별 보정"


def write(table, name):
    pd.DataFrame(table).to_csv(OUT / name, index=False, encoding="utf-8-sig")


def candidate_years(targets):
    artists = set(targets.가수ID)
    early_shows, traffic, hourly, allowed, park_days = early.training_inputs()
    yield early_shows.values(), traffic, hourly, allowed, park_days, early.HOLIDAYS
    # KSPO notice 4858 and KOPIS PF246476 both bill 성시경 as the lead with guests.
    events, park_days = m.b.calendar(m.e.INPUT, billed_artists_2024={"4858": "성시경"})
    traffic = pd.read_csv(
        m.e.INPUT / "차량_5분_2024_2025.csv.gz", index_col=0, parse_dates=True
    )
    hourly = pd.read_csv(
        m.e.INPUT / "인구_교통_기상_시간별.csv.gz", index_col=0, parse_dates=True
    )
    allowed, holidays = m.b.reference_calendar(
        events, park_days, traffic, m.e.INPUT, artists
    )
    yield (
        (r for r in events if r["공연일"].startswith("2024")),
        traffic,
        hourly,
        allowed,
        park_days,
        holidays,
    )


def prepare():
    OUT.mkdir(parents=True, exist_ok=True)
    targets = pd.read_csv(m.e.INPUT / "동결_12월검증목록.csv")
    artists, tours = set(targets.가수ID), set(targets.투어ID)
    meta, features, curves = [], [], []
    for events, traffic, hourly, allowed, park_days, holidays in candidate_years(
        targets
    ):
        for r in events:
            if r.get("가수ID") not in artists and not (
                {r.get("투어ID"), r.get("KOPIS_ID")} & tours
            ):
                continue
            ds = r["공연일"]
            assert ds < "2025-01-01"
            meta.append(r)
            if r["판정"]:
                continue
            try:
                case, x, refs = m.b.make_case(
                    r, traffic, hourly, allowed, park_days, holidays, training=True
                )
            except ValueError as exc:
                if str(exc) not in {
                    "과거 비교일 없음",
                    "당일 입차 기준일 미확인",
                    "종료 후 3시간 출차 범위 불완전",
                }:
                    raise
                r["판정"] = str(exc)
                continue
            r["평시참조일"] = "|".join(map(str, refs))
            assert len(case.observed) == 36 and all(str(ref) < ds for ref in refs)
            r["판정"] = "학습"
            features.append(
                dict(
                    공연일=ds,
                    가수ID=r["가수ID"],
                    투어ID=r["투어ID"],
                    유형표시=m.show_kind(r["공연명"]),
                    **{k: x[k] for k in m.b.BASE},
                )
            )
            curves.extend(
                dict(공연일=ds, 종료후_분=i * 5, 출차_대=int(v))
                for i, v in enumerate(case.observed)
            )
    write(sorted(meta, key=lambda r: r["공연일"]), "과거공연_검토.csv")
    write(features, "추가_공연별학습입력.csv")
    write(curves, "추가_공연별5분출차.csv")


def replay():
    released = m.ParkingData()
    strict = m.ParkingData((2022, 2023))
    known = m.ParkingData((2022, 2023), returning_history=True)
    default = "기본 2024·2025"
    predictions, audit_rows = [], []
    for split, frame in [
        ("12월이전", strict.train.loc["2025-09-13":"2025-11-30"]),
        ("12월", strict.test),
    ]:
        for day, target in frame.iterrows():
            normal = strict.background(day)
            frozen = {}
            for model, data in [(default, released), (STRICT, strict), (POOL, known)]:
                candidates, info = data.predict(day, target, normal)
                history = data.train.loc[info["학습일"].split("|")]
                matches, tours = data.matches(history, target)
                assert (
                    data.available.loc[history.index]
                    .lt(min(pd.Timestamp(day), m.b.CUT))
                    .all()
                )
                assert not (matches & (history.index.str[:4] >= day[:4])).any()
                if model != POOL:
                    assert not matches.any()
                frozen[model] = candidates[m.JOINT]
                if model == POOL:
                    frozen[DIRECT] = candidates[m.ARTIST_CURVE]
                    if not matches.any():
                        np.testing.assert_array_equal(frozen[DIRECT], frozen[POOL])
                    assert tours.sum() == len(
                        [d for d in info["이전연도_같은투어일"].split("|") if d]
                    )
                    assert np.isclose(
                        frozen[DIRECT].sum(), info["가수보정3시간총량_대"]
                    )
                audit_rows.append(
                    dict(
                        검증=split, 모델=model, 공연일=day, 가수ID=target.가수ID, **info
                    )
                )
            end = pd.Timestamp(strict.meta.at[day, "종료"])
            for i in range(36):
                predictions.append(
                    dict(
                        검증=split,
                        공연일=day,
                        가수ID=target.가수ID,
                        예정종료=end,
                        시각_KST=end + i * m.e.STEP,
                        종료후_분=5 * i,
                        **{model: curve[i] for model, curve in frozen.items()},
                    )
                )
    forecasts = pd.DataFrame(predictions)
    audits = pd.DataFrame(audit_rows)
    write(forecasts, "공연전_예측.csv")
    write(audits, "학습근거.csv")
    # Open the validation labels only after every prediction has been saved.
    obs = pd.read_csv(m.e.INPUT / "검증_관측과예측.csv").set_index(
        ["공연일", "종료후_분"]
    )
    archived = pd.read_csv(m.EARLY_PARKING / "12월_사전예측.csv")
    dec = forecasts[forecasts.검증.eq("12월")].set_index(["공연일", "종료후_분"])
    assert dec.index.equals(obs.index) and len(dec) == 432
    for model, label in [(default, "2024+2025"), (STRICT, "2022+2023+2024+2025")]:
        prev = archived[archived.모델.eq(label)].set_index(["공연일", "종료후_분"])
        assert prev.index.equals(dec.index)
        np.testing.assert_allclose(prev.예측출차_대, dec[model], atol=1e-7, rtol=0)
    details = []
    for day, g in forecasts.groupby("공연일"):
        actual = (
            obs.loc[day, "관측출차_대"].to_numpy()
            if day in strict.test.index
            else strict.curves.loc[day].to_numpy()
        )
        assert (
            g.종료후_분.tolist() == list(range(0, 180, 5)) and np.isfinite(actual).all()
        )
        forecasts.loc[g.index, "실측출차_대"] = actual
        row = audits[(audits.공연일 == day) & (audits.모델 == POOL)].iloc[0]
        for model in [default, STRICT, POOL, DIRECT]:
            details.append(
                dict(
                    검증=g.검증.iloc[0],
                    공연일=day,
                    가수ID=g.가수ID.iloc[0],
                    모델=model,
                    이전동일이력=bool(row.직접참조일),
                    종료근거=strict.meta.at[day, "종료근거"],
                    관측피크_분=5 * int(actual.argmax()),
                    **m.b.m.score_arrays(
                        g.예정종료.iloc[0], actual, g[model].to_numpy()
                    ),
                )
            )
    write(forecasts, "5분별_실측과예측.csv")
    scored = pd.DataFrame(details)
    write(scored, "회차별_오차.csv")
    dec = scored[scored.검증.eq("12월")]
    primary = dec[dec.종료근거.ne(m.b.ASSUMED)]
    before = scored[scored.검증.eq("12월이전")]
    scopes = [
        ("12월 공지", primary),
        ("12월 전체", dec),
        ("12월 이력 있음", dec[dec.이전동일이력]),
        ("12월 이력 없음", dec[~dec.이전동일이력]),
        ("12월이전 전체", before),
        ("12월이전 이력 있음", before[before.이전동일이력]),
    ]
    scopes.extend(dec.groupby("가수ID"))
    summary = []
    for label, group in scopes:
        if group.empty:
            continue
        means = group.groupby("모델")[m.e.METRICS].mean()
        for model, values in means.iterrows():
            summary.append(
                dict(
                    평가=label,
                    모델=model,
                    회차=group.공연일.nunique(),
                    가수=group.가수ID.nunique(),
                    **values,
                    **{
                        f"제외모델대비_{key}": val - means.at[STRICT, key]
                        for key, val in values.items()
                    },
                )
            )
    write(summary, "비교요약.csv")


def plot_december():
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager

    fonts = {font.name for font in font_manager.fontManager.ttflist}
    for family in (
        "Apple SD Gothic Neo",
        "Noto Sans CJK KR",
        "Malgun Gothic",
        "NanumGothic",
    ):
        if family in fonts:
            plt.rcParams["font.family"] = family
            break
    frame = pd.read_csv(OUT / "5분별_실측과예측.csv").query('검증=="12월"')
    peak_limit = 25 * np.ceil(frame[["실측출차_대", STRICT, DIRECT]].max().max() / 25)
    fig, axes = plt.subplots(4, 3, figsize=(12, 10), sharex=True, sharey=True)
    for ax, (day, g) in zip(axes.flat, frame.groupby("공연일"), strict=True):
        for col, label, color, ls in [
            ("실측출차_대", "실측", "#252c32", "-"),
            (STRICT, "동일 가수·투어 제외", "#a36533", "--"),
            (DIRECT, "이전 연도 가수별 보정", "#007a7c", "-"),
        ]:
            ax.plot(
                g.종료후_분,
                g[col],
                label=label,
                color=color,
                linestyle=ls,
                linewidth=1.6,
            )
        artist = g.가수ID.iloc[0].replace("day6", "DAY6")
        ax.set_title(f"{day[5:].replace('-', '/')}  {artist}", loc="left", fontsize=11)
        ax.set_xticks([0, 30, 60, 90, 120, 150, 180])
        ax.set_xlim(0, 180)
        ax.set_ylim(0, peak_limit)
        ax.grid(axis="y", alpha=0.18)
        ax.spines[["right", "top"]].set_visible(False)
    fig.suptitle(
        "2025년 12월 공연 예정 종료 후 올림픽공원 출차", x=0.08, ha="left", fontsize=17
    )
    fig.legend(
        *axes.flat[0].get_legend_handles_labels(),
        loc="upper right",
        bbox_to_anchor=(0.98, 0.941),
        ncols=3,
        frameon=False,
    )
    fig.text(0.08, 0.923, "DAY6 3회는 러닝타임 120분 가정", fontsize=10)
    fig.supxlabel("예정 종료 후 경과 시간 (분)")
    fig.supylabel("5분간 출차 (대)")
    fig.subplots_adjust(
        left=0.08, right=0.98, top=0.855, bottom=0.075, hspace=0.43, wspace=0.12
    )
    fig.savefig(OUT / "12월_출차곡선.png", dpi=150, facecolor="white")
    plt.close(fig)


if __name__ == "__main__":
    prepare()
    replay()
    plot_december()
