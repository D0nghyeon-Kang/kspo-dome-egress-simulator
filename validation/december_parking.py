"""Train on pre-December concerts and score the recovered December 2025 parking records."""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

if __package__:
    from . import (
        compare_parking_curves as m,
        parking_event_bins as eb,
        unseen_artist as u,
    )
    from .evaluate_unseen_hourly import ARTISTS
else:
    import compare_parking_curves as m
    import parking_event_bins as eb
    import unseen_artist as u
    from evaluate_unseen_hourly import ARTISTS

OUT = eb.ROOT / "data/processed/parking/december_2025_holdout"
CUT = pd.Timestamp("2025-12-01")
PRIMARY = "공지 종료"
ASSUMED = "120분 가정"
OLD = "기존 사전 모델"
ANA25 = "유사곡선 2025"
ANA24 = "유사곡선 2024+2025"
REG25 = "전날 예측 2025"
REG24 = "전날 예측 2024+2025"
NOWOLD = "기존 시작직전 모델"
NOW25 = "시작직전 2025"
NOW24 = "시작직전 2024+2025"
BASE = [
    "시작시",
    "종료시",
    "러닝타임",
    "토요일",
    "일요일공휴일",
    "주변행사수",
    "계절sin",
    "계절cos",
    "평시출차",
    "기온_전날예보",
    "강수_전날예보",
]
NOW = [
    "직전2시간_입차배율",
    "직전_내국인생활인구",
    "직전_지하철5_하차",
    "직전_지하철9_하차",
    "직전_버스15_승차",
    "직전_기온_재분석",
    "직전_강수_재분석",
]
# Same tour and encore notices at this venue may have different catalogue IDs.
SAME_TOUR = {"4832": "4802", "4845": "4806", "4882": "4815", "4899": "4829"}
HELD_NAMES = re.compile(
    r"성시경|이문세|데이식스|지오디|(?<![A-Za-z])(?:god|day\s*6)(?![A-Za-z])", re.I
)


def duration(text):
    match = re.fullmatch(
        r"\s*(?:총\s*)?(\d+)\s*분\s*(?:예정)?\s*(?:\([^()]*\))?\s*", text
    )
    return int(match[1]) if match and int(match[1]) > 0 else None


def calendar(input_dir, *, billed_artists_2024=None):
    notices = pd.read_csv(
        input_dir / "공원_공식일정_2024_2025.csv.gz", dtype=str, keep_default_na=False
    )
    kopis_dir = eb.ROOT / "data/raw/kopis_v1"
    sessions = {}
    for file in ["kspo_dome_sessions_2024.csv", "kspo_dome_sessions.csv"]:
        for s in eb.read_csv(kopis_dir / file):
            if s["날짜"] in sessions:
                raise ValueError("중복 KOPIS 일자 " + s["날짜"])
            sessions[s["날짜"]] = s
    session_ids = {}
    dome = notices[notices.장소.str.contains("KSPO DOME")]
    for _, r in dome.iterrows():
        if r.날짜 in sessions:
            session_ids.setdefault(r.행사ID, set()).add(sessions[r.날짜]["KOPIS_ID"])
    events = []
    for day, group in notices.groupby("날짜"):
        rows = group[group.장소.str.contains("KSPO DOME")]
        if rows.empty:
            continue
        if len(rows) != 1:
            raise ValueError("겹치는 DOME 공지 " + day)
        r = rows.iloc[0]
        artist = (
            (billed_artists_2024 or {}).get(r.행사ID, r.가수)
            if day.startswith("2024")
            else ARTISTS.get(r.행사ID)
        )
        tours = session_ids.get(r.행사ID, set())
        if len(tours) > 1:
            raise ValueError("공원 공지와 투어ID 확인 필요 " + day)
        notice_tour = "KSPO-" + SAME_TOUR.get(r.행사ID, r.행사ID)
        tour = notice_tour if day.startswith("2024") else next(iter(tours), notice_tour)
        near = group[
            (group.전날까지등록 == "1") & (~group.장소.str.contains("KSPO DOME"))
        ]
        reason = ""
        mins = duration(r.공지_소요시간)
        how = PRIMARY
        s = sessions.get(day, {})
        if s and (
            s["회차수"] != "1"
            or s["마지막_시작"] != r.KSPO_시작시각
            or (mins and s["러닝타임_분"] and mins != int(s["러닝타임_분"]))
        ):
            reason = "공원·KOPIS 회차 또는 시각 불일치"
        if not mins:
            if (
                s.get("러닝타임_분")
                and s.get("마지막_시작") == r.KSPO_시작시각
                and s.get("회차수") == "1"
            ):
                mins = int(s["러닝타임_분"])
                how = "KOPIS 예정 종료"
            elif day >= "2025-12-01" and artist == "DAY6":
                mins = 120
                how = ASSUMED
            else:
                reason = "예정 러닝타임 미확인"
        if not artist or r.장소 != "KSPO DOME":
            reason = "단일 주가수 또는 단일 장소 미확인"
        elif r.전날까지등록 != "1":
            reason = "전날까지 공지 미확인"
        elif not re.fullmatch(r"\d\d:\d\d", r.KSPO_시작시각):
            reason = "시작시각 미확인 또는 다회차"
        start = (
            pd.Timestamp(f"{day} {r.KSPO_시작시각}")
            if re.fullmatch(r"\d\d:\d\d", r.KSPO_시작시각)
            else None
        )
        end = start + pd.Timedelta(minutes=mins) if start and mins else None
        if end and end.minute % 5:
            reason = "5분 경계 밖 예정 종료"
        events.append(
            dict(
                공연일=day,
                가수=artist or "",
                가수ID=u.artist_id(artist or ""),
                투어ID=tour,
                공연명=r.공연명,
                시작=start,
                종료=end,
                종료근거=how if mins else "",
                주변행사수=len(near),
                이웃공연="|".join(near.공연명),
                출처=r.출처,
                공연ID=r.행사ID,
                KOPIS_ID=s.get("KOPIS_ID", ""),
                판정=reason,
            )
        )
    return events, set(pd.to_datetime(notices.날짜).dt.date)


def time_window(traffic, start, n, col):
    ix = pd.date_range(start, periods=n, freq="5min")
    if ix[0] < traffic.index[0] or ix[-1] > traffic.index[-1]:
        return None
    df = traffic.loc[ix]
    return df[col].to_numpy() if df.입차기준일수록.all() else None


def controls_for(day, end, allowed, park_days, *, reference_year=None):
    limit = min(pd.Timestamp(day), CUT)
    candidates = []
    for d in allowed:
        if d.year != (reference_year or day.year) or d >= limit.date():
            continue
        last = (end + pd.Timedelta(days=(d - day).days, minutes=175)).date()
        if last >= limit.date() or (
            last != d and (last in park_days or last not in allowed)
        ):
            continue
        candidates.append(d)
    same = [d for d in candidates if d.weekday() == day.weekday()]
    kind = [d for d in candidates if (d.weekday() >= 5) == (day.weekday() >= 5)]
    for group in (same, kind):
        if len(group) >= 3:
            return sorted(group)[-8:]
    return sorted(candidates)[-8:]


def make_case(row, traffic, hourly, allowed, park_days, holidays, *, training):
    day = date.fromisoformat(row["공연일"])
    start, end = row["시작"], row["종료"]
    dates = controls_for(day, end, allowed, park_days)
    if not dates:
        raise ValueError("과거 비교일 없음")
    pre = start - pd.Timedelta(hours=2)
    if training and end + pd.Timedelta(hours=3) > CUT:
        raise ValueError("학습 관측기간 초과")
    prior = [d - day for d in dates]
    normal = np.mean(
        [time_window(traffic, end + off, 36, "출차") for off in prior], axis=0
    )
    reference_in = np.mean(
        [time_window(traffic, pre + off, 24, "입차").sum() for off in prior]
    )
    intake = time_window(traffic, pre, 24, "입차")
    if intake is None:
        raise ValueError("당일 입차 기준일 미확인")
    observed = time_window(traffic, end, 36, "출차") if training else None
    if training and observed is None:
        raise ValueError("종료 후 3시간 출차 범위 불완전")
    event = eb.CalendarDay(
        day,
        row["공연명"],
        row["투어ID"],
        start.strftime("%H:%M"),
        start.strftime("%H:%M"),
        end.strftime("%H:%M"),
        row["주변행사수"],
        8000,
        "",
        row["출처"],
    )
    case = m.Case(event, end, int(intake.sum()), reference_in, normal, observed)
    last_hour = start.floor("h") - pd.Timedelta(hours=1)
    x = hourly.loc[last_hour]
    fore = hourly.loc[start.floor("h")]
    angle = 2 * np.pi * day.timetuple().tm_yday / 365.25
    f = dict(
        zip(
            BASE,
            [
                start.hour + start.minute / 60,
                end.hour + end.minute / 60 + (end.date() - day).days * 24,
                (end - start).total_seconds() / 60,
                float(day.weekday() == 5),
                float(day.weekday() == 6 or day in holidays),
                event.nearby,
                np.sin(angle),
                np.cos(angle),
                normal.sum(),
                fore.기온_전날예보,
                fore.강수_전날예보,
            ],
            strict=True,
        )
    )
    f[NOW[0]] = np.log2((case.intake + 1) / (reference_in + 1))
    for name in NOW[1:]:
        f[name] = x[name.removeprefix("직전_")]
    return case, f, dates


def fit_ridge(train, feature_map, artists, columns):
    """Equal artist weights; center, scale and impute solely on this training split."""
    X = np.array([[feature_map[c.event.day][k] for k in columns] for c in train])
    Y = np.stack([c.observed - c.normal_out for c in train])
    cnt = Counter(artists[c.event.day] for c in train)
    weights = np.array([1 / cnt[artists[c.event.day]] for c in train])
    weights *= len(train) / weights.sum()
    return fit_weighted_ridge(X, Y, weights, columns)


def fit_weighted_ridge(X, Y, weights, columns):
    """Fit the common residual-curve model with positive sample weights."""
    center = np.nanmedian(X, axis=0)
    if not np.isfinite(center).all():
        raise ValueError("학습 열 전체 누락")
    X = np.where(np.isfinite(X), X, center)
    mu = np.average(X, axis=0, weights=weights)
    sd = np.sqrt(np.average((X - mu) ** 2, axis=0, weights=weights))
    sd[sd < 1e-8] = 1
    Z = (X - mu) / sd
    mean_y = np.average(Y, axis=0, weights=weights)
    beta = np.linalg.solve(
        (Z.T * weights) @ Z + 15 * np.eye(len(columns)), (Z.T * weights) @ (Y - mean_y)
    )
    return dict(
        columns=columns,
        median=center.tolist(),
        mean=mu.tolist(),
        scale=sd.tolist(),
        intercept=mean_y.tolist(),
        coef=beta.tolist(),
        alpha=15,
    )


def ridge_curve(model, features, normal):
    x = np.array([features[k] for k in model["columns"]])
    x = np.where(np.isfinite(x), x, model["median"])
    residual = (x - model["mean"]) / model["scale"] @ model["coef"] + model["intercept"]
    # Smooth the learned residual over adjacent five-minute bins, keeping its sum.
    smooth = np.convolve(
        np.pad(residual, 1, mode="edge"), [0.25, 0.5, 0.25], mode="valid"
    )
    return np.maximum(0, normal + smooth)


def legacy(catalog, held_artists, held_tours):
    directory = m.OUT
    obs = pd.read_csv(directory / "5분별_예측과_관측.csv")
    meta = pd.read_csv(directory / "공연일_목록과_자료범위.csv").set_index("공연일")
    lookup = {r["공연일"]: r for r in catalog}
    cases = []
    for ds, g in obs[obs.검증 == m.LOTO].groupby("공연일"):
        row = lookup[ds]
        r = meta.loc[ds]
        if (
            ds >= "2025-12-01"
            or row["가수ID"] in held_artists
            or row["투어ID"] in held_tours
            or HELD_NAMES.search(row["공연명"] + " " + row["이웃공연"])
        ):
            continue
        g = g.sort_values("종료후_분")
        if g.종료후_분.tolist() != list(range(0, 180, 5)) or not row["가수ID"]:
            raise ValueError(ds)
        end = pd.Timestamp(g.iloc[0]["5분시작_KST"])
        ev = eb.CalendarDay(
            date.fromisoformat(ds),
            r.공연명,
            r.투어ID,
            r.첫_시작_KST,
            r.첫_시작_KST,
            end.strftime("%H:%M"),
            int(r.전날공지_주변행사수),
            8000,
            "",
            "기존 검증표",
        )
        cases.append(
            m.Case(
                ev,
                end,
                r.첫시작전2시간_입차_대,
                r.평시2시간_입차_대,
                g.평시_대.to_numpy(),
                g.관측_대.to_numpy(),
            )
        )
    return cases


def save(out, name, rows):
    pd.DataFrame(rows).to_csv(out / name, encoding="utf-8-sig", index=False)


def reference_calendar(events, park_days, traffic, input_dir, held_artists):
    covered = set(traffic.index[traffic.입차기준일수록].date)
    team = eb.read_csv(
        eb.ROOT / "data/raw/data_inputs_v2/subway/day_classification_2025.csv"
    )
    spill = {
        date.fromisoformat(r["공연일"]) + timedelta(days=1)
        for r in events
        if r["가수ID"] in held_artists
        or HELD_NAMES.search(r["공연명"] + " " + r["이웃공연"])
    }
    allowed = {d for d in covered - park_days if d.year == 2024}
    allowed.update(
        date.fromisoformat(r["날짜"])
        for r in team
        if r["구분"] == "비공연일"
        and date.fromisoformat(r["날짜"]) in covered - park_days
    )
    allowed -= spill
    holidays = set(
        pd.to_datetime(pd.read_csv(input_dir / "공휴일_2025.csv").날짜).dt.date
    )
    # Korean public holidays falling Mon–Sat, including substitute holidays and election day.
    holidays.update(
        date.fromisoformat("2024-" + d)
        for d in "01-01 02-09 02-10 02-12 03-01 04-10 05-06 05-15 06-06 08-15 09-16 09-17 09-18 10-01 10-03 10-09 12-25".split()
    )
    return allowed, holidays


def run(out, input_dir=OUT):
    out.mkdir(parents=True, exist_ok=True)
    events, park_days = calendar(input_dir)
    held = [r for r in events if r["공연일"] >= "2025-12-01"]
    held_artists = {r["가수ID"] for r in held}
    held_tours = {r["투어ID"] for r in held}
    if len(held) != 12 or len(held_artists) != 4 or any(r["판정"] for r in held):
        raise ValueError("12월 검증 달력 확인 필요")
    save(out, "동결_12월검증목록.csv", held)
    traffic = pd.read_csv(
        input_dir / "차량_5분_2024_2025.csv.gz", index_col=0, parse_dates=True
    )
    hourly = pd.read_csv(
        input_dir / "인구_교통_기상_시간별.csv.gz", index_col=0, parse_dates=True
    )
    allowed, holidays = reference_calendar(
        events, park_days, traffic, input_dir, held_artists
    )
    train = []
    test = []
    f = {}
    artists = {}
    logs = []
    for r in events:
        is_test = r["공연일"] >= "2025-12-01"
        if not is_test and (
            r["가수ID"] in held_artists
            or r["투어ID"] in held_tours
            or HELD_NAMES.search(r["공연명"] + " " + r["이웃공연"])
        ):
            r["판정"] = "검증 가수·투어 전체 제외"
        refs = []
        if not r["판정"]:
            try:
                c, x, refs = make_case(
                    r,
                    traffic,
                    hourly,
                    allowed,
                    park_days,
                    holidays,
                    training=not is_test,
                )
            except ValueError as ex:
                if str(ex) not in (
                    "과거 비교일 없음",
                    "당일 입차 기준일 미확인",
                    "종료 후 3시간 출차 범위 불완전",
                    "학습 관측기간 초과",
                ):
                    raise
                r["판정"] = str(ex)
            else:
                (test if is_test else train).append(c)
                f[c.event.day] = x
                artists[c.event.day] = r["가수ID"]
                r["판정"] = "검증" if is_test else "학습"
        logs.append({**r, "평시참조일": "|".join(map(str, refs))})
    if len(test) != len(held):
        raise ValueError("검증 회차 누락")
    base = legacy(events, held_artists, held_tours)
    year25 = [c for c in train if c.event.day.year == 2025]
    for c in train + base:
        if (
            c.end + pd.Timedelta(hours=3) > CUT
            or c.event.tour in held_tours
            or artists.get(c.event.day) in held_artists
        ):
            raise AssertionError(c.event.day)
    save(out, "전체공연_학습판정.csv", logs)
    for name, cases in [("공연별_학습입력.csv", train), ("공연별_검증입력.csv", test)]:
        save(
            out,
            name,
            [
                {
                    "공연일": c.event.day,
                    "가수ID": artists[c.event.day],
                    "투어ID": c.event.tour,
                    **f[c.event.day],
                }
                for c in cases
            ],
        )
    save(
        out,
        "학습용_5분곡선.csv",
        [
            {
                "공연일": c.event.day,
                "가수ID": artists[c.event.day],
                "투어ID": c.event.tour,
                "종료후_분": 5 * i,
                "출차_대": v,
                "평시_대": c.normal_out[i],
            }
            for c in train
            for i, v in enumerate(c.observed)
        ],
    )
    models = {
        name: fit_ridge(rows, f, artists, cols)
        for name, rows, cols in [
            (REG25, year25, BASE),
            (REG24, train, BASE),
            (NOW25, year25, BASE + NOW),
            (NOW24, train, BASE + NOW),
        ]
    }
    (out / "회귀모델.json").write_text(
        json.dumps(models, ensure_ascii=False, allow_nan=False), encoding="utf-8"
    )
    shifted = m.pf.replay([{"scenario": "R1120", "people": 8000}])[0]["60분보정"][
        "5분_출차대수"
    ]
    fixed = np.array((shifted + [0] * 36)[:36])
    pred = []
    audit = []
    for c in test:
        day = c.event.day
        pp = {
            name: ridge_curve(reg, f[day], c.normal_out) for name, reg in models.items()
        }
        for name, rows, intake in [
            (OLD, base, False),
            (ANA25, year25, False),
            (ANA24, train, False),
            (NOWOLD, base, True),
        ]:
            analog, neighbors = m.analog(c, rows, use_intake=intake)
            pp[name] = m.project_peak(analog, fixed)
            audit.append(
                dict(
                    공연일=day,
                    방법=name,
                    학습후보일=len(rows),
                    선택한회차="|".join(str(n.event.day) for n in neighbors),
                )
            )
        for i in range(36):
            pred.append(
                {
                    "공연일": day,
                    "가수ID": artists[day],
                    "종료후_분": 5 * i,
                    "구간시작_KST": c.end + pd.Timedelta(minutes=i * 5),
                    **{k: v[i] for k, v in pp.items()},
                }
            )
    save(out, "검증_예측곡선.csv", pred)
    save(out, "이웃선택.csv", audit)
    pd_pred = pd.DataFrame(pred)
    metrics = []
    observations = []
    for c in test:
        g = pd_pred[pd_pred.공연일 == c.event.day]
        obs = time_window(traffic, c.end, 36, "출차")
        if obs is None:
            raise ValueError("검증 원본 수록 범위 불완전")
        row = next(r for r in held if r["공연일"] == str(c.event.day))
        for i, v in enumerate(obs):
            observations.append({**g.iloc[i].to_dict(), "관측출차_대": int(v)})
        for name in [OLD, ANA25, ANA24, REG25, REG24, NOWOLD, NOW25, NOW24]:
            metrics.append(
                dict(
                    구분=row["종료근거"],
                    공연일=c.event.day,
                    가수=row["가수"],
                    투어ID=row["투어ID"],
                    방법=name,
                    **m.score_arrays(c.end, obs, g[name].to_numpy()),
                )
            )
    save(out, "회차별_성능.csv", metrics)
    save(out, "검증_관측과예측.csv", observations)
    df = pd.DataFrame(metrics)
    summary = []
    for label, ds in [
        ("공지종료", df[df.구분 != ASSUMED]),
        ("DAY6_가정", df[df.구분 == ASSUMED]),
        ("전체_가정포함", df),
    ]:
        for name, g in ds.groupby("방법"):
            for weight, values in [
                ("공연일", g[m.METRICS]),
                ("가수", g.groupby("가수")[m.METRICS].mean()),
            ]:
                summary.append(
                    dict(
                        범위=label,
                        가중=weight,
                        방법=name,
                        공연일수=len(g),
                        가수수=g.가수.nunique(),
                        **values.mean().to_dict(),
                    )
                )
    save(out, "모델별_성능.csv", summary)
    print(
        "기존",
        len(base),
        "연도별 학습",
        Counter(c.event.day.year for c in train),
        "검증",
        len(test),
    )


def plot(out):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    from matplotlib.ticker import MaxNLocator

    for family in (
        "Apple SD Gothic Neo",
        "Noto Sans CJK KR",
        "Malgun Gothic",
        "NanumGothic",
    ):
        if any(f.name == family for f in font_manager.fontManager.ttflist):
            plt.rcParams["font.family"] = family
            break
    plt.rcParams["axes.unicode_minus"] = False
    table = pd.read_csv(out / "검증_관측과예측.csv")
    calendar_days = pd.read_csv(out / "동결_12월검증목록.csv").set_index("공연일")
    series = [
        ("관측출차_대", "실제 출차", "#182b38", "-", 1.9),
        (OLD, "기존 사전 모델", "#8b6b53", "--", 1.4),
        (REG24, "2024·2025년 학습 모델", "#007c86", "-", 1.5),
    ]
    fig, axes = plt.subplots(4, 3, figsize=(12, 10), sharex=True, sharey=True)
    ymax = table[[s[0] for s in series]].max().max() * 1.06
    for ax, (day, g) in zip(axes.flat, table.groupby("공연일"), strict=True):
        event = calendar_days.loc[day]
        assumed = " · 종료 가정" if event.종료근거 == ASSUMED else ""
        ax.set_title(
            f"{day[5:].replace('-', '/')}   {event.가수}{assumed}",
            loc="left",
            fontsize=12,
        )
        for col, title, color, style, width in series:
            ax.stairs(
                g[col],
                np.arange(0, 181, 5),
                baseline=None,
                label=title,
                color=color,
                linestyle=style,
                linewidth=width,
            )
        ax.set_xlim(0, 180)
        ax.set_ylim(0, ymax)
        ax.set_xticks([0, 60, 120, 180])
        ax.yaxis.set_major_locator(MaxNLocator(nbins=4, integer=True))
        ax.grid(axis="y", alpha=0.20)
        ax.tick_params(length=2, labelsize=9)
        ax.spines[["top", "right"]].set_visible(False)
    fig.subplots_adjust(
        left=0.08, right=0.985, top=0.88, bottom=0.075, wspace=0.15, hspace=0.43
    )
    fig.text(
        0.08,
        0.985,
        "2025년 12월 KSPO DOME 공연일 출차",
        size=21,
        weight="bold",
        va="top",
    )
    fig.text(0.08, 0.932, "올림픽공원 전체 주차장  ·  공연 전날 기준 예측", size=11)
    fig.legend(
        *axes[0, 0].get_legend_handles_labels(),
        loc="upper right",
        bbox_to_anchor=(0.985, 0.955),
        frameon=False,
        ncol=3,
    )
    fig.supxlabel("공연 예정 종료 후 경과 시간 (분)", y=0.016, size=12)
    fig.supylabel("5분간 출차 대수 (대)", x=0.013, size=12)
    fig.savefig(out / "12월_공연별_출차곡선.png", dpi=160, facecolor="white")
    plt.close(fig)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--inputs", type=Path, default=OUT)
    ap.add_argument("--out", type=Path, default=OUT)
    a = ap.parse_args()
    run(a.out, a.inputs)
    plot(a.out)
