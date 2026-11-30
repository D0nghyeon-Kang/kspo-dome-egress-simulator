"""Decompose errors in the saved parking peaks with independently recorded show-end clocks."""

import numpy as np
import pandas as pd

from . import parking_context as context, select_encore as model

ROOT = model.e.INPUT
OUT = ROOT / "확인종료_피크오차"
DIRECT, INFERRED = "종료 시각 명시", "소요시간 환산"
POST, ORIGINAL = "확인 종료부터 3시간", "예정 종료부터 3시간"
LABELS = {
    "shinee태민": "태민",
    "zerobaseone": "ZEROBASEONE",
    "ive": "IVE",
    "enhypen": "ENHYPEN",
}


def minutes(delta):
    return int(delta / pd.Timedelta(minutes=1))


def first_peak(anchor, values):
    bands = model.b.m.peaks(values)
    if not bands:
        raise ValueError(f"양수 출차 피크 없음 {anchor}")
    return anchor + pd.Timedelta(minutes=bands[0][0]), model.b.m.pf.bands(anchor, bands)


def decompose(scheduled, actual, forecast, rerun, observed):
    # For both forecasts the observed target is exactly the same five-minute bin.
    delay = minutes(actual - scheduled)
    old_lag = minutes(forecast - scheduled)
    observed_lag = minutes(observed - actual)
    rerun_lag = minutes(rerun - actual)
    old_error = minutes(forecast - observed)
    shift_error = old_lag - observed_lag
    new_error = rerun_lag - observed_lag
    if old_error != shift_error - delay:
        raise ValueError("시각 오차 분해 불일치")
    return dict(
        종료지연_분=delay,
        원래모델_종료후간격_분=old_lag,
        관측_확인종료후간격_분=observed_lag,
        재계산_종료후간격_분=rerun_lag,
        기준시각오차_분=-delay,
        기존피크오차_분=old_error,
        시각이동만_피크오차_분=shift_error,
        재계산_피크오차_분=new_error,
        절대오차감소_분=abs(old_error) - abs(new_error),
    )


def replay(data, hidden, archive, day, original, anchor):
    meta = data.meta.loc[day]
    t = original.copy()
    # Keep historical reference days fixed; only move their clock window.
    normal = data.background(day, minutes(anchor - pd.Timestamp(meta.종료)))
    t["종료시"] = (anchor - pd.Timestamp(day)).total_seconds() / 3600
    t["러닝타임"] = minutes(anchor - pd.Timestamp(meta.시작))
    t["평시출차"] = normal.sum()
    surrounding = context.context_for_show(archive, day, t, anchor)
    curves, audit = context.forecasts(hidden, archive, day, t, normal, surrounding)
    return curves[context.BOTH], audit


def evaluate():
    data = model.ParkingData((2022, 2023), returning_history=True)
    archive = context.archived_context()
    cases = pd.concat([data.train.loc["2025":], data.test], verify_integrity=True)
    fixed = pd.read_csv(ROOT / "시작직전_입차총량보정/61회_5분예측.csv").pivot(
        index="공연일", columns="종료후_분", values="전날출차_대"
    )
    scored = pd.read_csv(ROOT / "시작직전_입차총량보정/공연별_오차.csv").set_index(
        "공연일"
    )
    clocks = pd.read_csv(ROOT / "앵콜종료_보정/회차별_종료근거.csv").set_index("공연일")
    if (
        not clocks.index.is_unique
        or not fixed.index.equals(scored.index)
        or list(fixed.columns) != list(range(0, 180, 5))
    ):
        raise ValueError("사전 예측과 종료 근거 날짜 또는 5분 격자 확인 필요")
    raw = pd.read_csv(
        ROOT / "차량_5분_2024_2025.csv.gz",
        index_col="시각_KST",
        parse_dates=True,
        usecols=["시각_KST", "출차", "입차기준일수록"],
    )
    coverage = raw.입차기준일수록.groupby(raw.index.normalize()).sum().eq(288)
    rows, curves = [], []
    for day, e in clocks.dropna(subset=["비교용종료_KST"]).iterrows():
        row = cases.loc[day]
        if e.가수ID != row.가수ID or e.투어ID != row.투어ID:
            raise ValueError(f"종료 기록 공연 식별 불일치 {day}")
        scheduled, actual = pd.Timestamp(e.종료), pd.Timestamp(e.비교용종료_KST)
        if scheduled != pd.Timestamp(data.meta.at[day, "종료"]):
            raise ValueError(f"예정 종료 불일치 {day}")
        hidden = context.exclude(data, row)
        old, old_audit = replay(data, hidden, archive, day, row, scheduled)
        new, new_audit = replay(data, hidden, archive, day, row, actual)
        np.testing.assert_allclose(old, fixed.loc[day], atol=1e-7, rtol=0)
        forecast, old_bands = first_peak(scheduled, fixed.loc[day])
        rerun, new_bands = first_peak(actual, new)
        if old_bands != scored.at[day, "시작직전_피크_KST"]:
            raise ValueError(f"총량 보정 전후 피크 불일치 {day}")
        if old_audit["학습일"] != new_audit["학습일"] or day in old_audit[
            "학습일"
        ].split("|"):
            raise ValueError(f"학습 자료 변경 {day}")
        bounds = pd.date_range(
            min(scheduled, actual).normalize() - pd.Timedelta(days=1),
            (max(scheduled, actual) + pd.Timedelta(minutes=175)).normalize(),
        )
        if not coverage.reindex(bounds).eq(True).all():
            raise ValueError(f"차량 출차 관측 범위 미확인 {day}")
        for label, anchor, prediction in [
            (ORIGINAL, scheduled, old),
            (POST, actual, new),
        ]:
            truth = model.e.observed_window(raw, anchor)
            peak, bands = first_peak(anchor, truth)
            if label == ORIGINAL and bands != scored.at[day, "관측피크_KST"]:
                raise ValueError(f"보관된 관측 피크 불일치 {day}")
            stats = decompose(scheduled, actual, forecast, rerun, peak)
            rows.append(
                dict(
                    공연일=day,
                    가수=LABELS.get(e.가수ID, e.가수ID),
                    투어ID=e.투어ID,
                    근거구분=INFERRED if e.근거종류 == INFERRED else DIRECT,
                    종료근거=e.근거종류,
                    관측창=label,
                    예정종료_KST=scheduled,
                    확인또는환산종료_KST=actual,
                    기존예측피크_KST=forecast,
                    단순시각이동피크_KST=forecast + (actual - scheduled),
                    재계산피크_KST=rerun,
                    관측피크_KST=peak,
                    관측최대_5분출차_대=truth.max(),
                    관측동률구간=bands,
                    기존예측동률구간=old_bands,
                    재계산동률구간=new_bands,
                    **stats,
                    기존지연선택=old_audit.get("지연선택", False),
                    재계산지연선택=new_audit.get("지연선택", False),
                    주변행사수=row.주변행사수,
                    공원일정URL=e.출처,
                    종료출처URL=e.관람기록URL,
                )
            )
            curves.extend(
                dict(
                    공연일=day,
                    기준=label,
                    구간시작_KST=anchor + pd.Timedelta(minutes=5 * i),
                    경과_분=5 * i,
                    모델출차_대=p,
                    관측출차_대=v,
                )
                for i, (p, v) in enumerate(zip(prediction, truth, strict=True))
            )
    return pd.DataFrame(rows), pd.DataFrame(curves)


def summarize(rows):
    summaries = []
    for (evidence, window), group in rows.groupby(["근거구분", "관측창"], sort=False):
        for name, col in [
            ("기존 예정 종료", "기존피크오차_분"),
            ("시각만 이동", "시각이동만_피크오차_분"),
            ("실제 종료 입력 재계산", "재계산_피크오차_분"),
        ]:
            val = group[col]
            gain = group.기존피크오차_분.abs() - val.abs()
            summaries.append(
                dict(
                    근거구분=evidence,
                    관측창=window,
                    방법=name,
                    회차=len(group),
                    가수수=group.가수.nunique(),
                    평균절대오차_분=val.abs().mean(),
                    가수균등_평균절대오차_분=val.abs()
                    .groupby(group.가수)
                    .mean()
                    .mean(),
                    부호평균오차_분=val.mean(),
                    평균절대오차감소_분=gain.mean(),
                    개선=int((gain > 0).sum()),
                    동일=int((gain == 0).sum()),
                    악화=int((gain < 0).sum()),
                    관측간격중앙값_분=group.관측_확인종료후간격_분.median(),
                )
            )
    return pd.DataFrame(summaries)


def plot(main):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager

    fonts = {f.name for f in font_manager.fontManager.ttflist}
    plt.rcParams["axes.unicode_minus"] = False
    for name in (
        "Apple SD Gothic Neo",
        "AppleGothic",
        "Noto Sans CJK KR",
        "NanumGothic",
    ):
        if name in fonts:
            plt.rcParams["font.family"] = name
            break
    fig, ax = plt.subplots(figsize=(10, 6.1), layout="constrained")
    y = np.arange(len(main))
    obs = main.관측_확인종료후간격_분
    old = obs + main.기존피크오차_분
    new = main.재계산_종료후간격_분
    ax.hlines(
        y,
        np.minimum.reduce([old, obs, new]),
        np.maximum.reduce([old, obs, new]),
        color="#b9c2c9",
        lw=1.3,
    )
    ax.scatter(old, y - 0.12, label="예정 종료 입력", marker="s", color="#2166ac", s=48)
    ax.scatter(new, y + 0.12, label="확인 종료 입력", marker="D", color="#b95111", s=46)
    ax.scatter(
        obs, y, label="실제 출차 피크", marker="o", color="#162b30", s=48, zorder=3
    )
    ax.axvline(0, color="#6c737a", ls="--", lw=1)
    ax.grid(axis="x", alpha=0.2)
    ax.set(
        yticks=y,
        yticklabels=main.공연일.str[5:] + "   " + main.가수,
        xlabel="확인된 공연 종료 기준 경과 시간 (분, 0 = 종료)",
        title="2025년 공연별 올림픽공원 출차 피크",
    )
    ax.invert_yaxis()
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.12), ncols=3, frameon=False)
    ax.spines[["top", "right", "left"]].set_visible(False)
    fig.savefig(OUT / "공연별_피크비교.png", dpi=180)
    plt.close(fig)


def main():
    rows, curves = evaluate()
    summary = summarize(rows)
    OUT.mkdir(exist_ok=True)
    for filename, frame in [
        ("공연별_오차분해", rows),
        ("평균오차_비교", summary),
        ("기준별_5분출차", curves),
    ]:
        frame.to_csv(OUT / (filename + ".csv"), index=False, encoding="utf-8-sig")
    plot(rows[(rows.근거구분 == DIRECT) & (rows.관측창 == POST)])
    print(summary.round(2).to_string(index=False))


if __name__ == "__main__":
    main()
