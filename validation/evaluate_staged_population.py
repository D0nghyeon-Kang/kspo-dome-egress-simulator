"""Compare all stages on fixed clock times, holding out both artist and tour."""

import argparse
from collections import defaultdict
from datetime import timedelta
from pathlib import Path
from statistics import mean

from . import evaluate_selective_tail as prior, staged_population as model
from . import nearby_egress as nearby, unseen_artist as park

OUT = park.DATA / "종료_절반_후반_분리검증"
METRICS = (
    "종료절대오차_분",
    "시계50절대오차_분",
    "시계90절대오차_분",
    "시계5분곡선_MAE_pctp",
    "종료후50소요_절대오차_분",
    "종료후90소요_절대오차_분",
    "종료후5분곡선_MAE_pctp",
)


def score(forecast, obs):
    delta = (forecast.end - obs["end"]).total_seconds() / 60
    actual_end_known = obs["kind"] != "예정기준"
    marks = forecast.marks
    err50, err90 = (
        delta + marks[i] - obs[key] for i, key in ((4, "obs50"), (8, "obs90"))
    )
    return {
        "모델종료_KST": forecast.end,
        "채점기준_KST": obs["end"],
        "예측50_KST": forecast.end + timedelta(minutes=marks[4]),
        "예측90_KST": forecast.end + timedelta(minutes=marks[8]),
        "관측50_KST": obs["end"] + timedelta(minutes=obs["obs50"]),
        "관측90_KST": obs["end"] + timedelta(minutes=obs["obs90"]),
        "예측종료후50_분": marks[4],
        "관측기준후50_분": obs["obs50"],
        "예측50→90_분": marks[8] - marks[4],
        "관측50→90_분": obs["obs90"] - obs["obs50"],
        "종료부호오차_분": delta if actual_end_known else None,
        "시계50부호오차_분": err50,
        "시계90부호오차_분": err90,
        "후반보정실행": forecast.applied,
        "관측시점수": len(obs["curve"]),
        **dict(
            zip(
                METRICS,
                (
                    abs(delta) if actual_end_known else None,
                    abs(err50),
                    abs(err90),
                    park.curve_mae(marks, obs["curve"], -delta),
                    abs(marks[4] - obs["obs50"]) if actual_end_known else None,
                    abs(marks[8] - obs["obs90"]) if actual_end_known else None,
                    park.curve_mae(marks, obs["curve"]) if actual_end_known else None,
                ),
            )
        ),
    }


def summary(rows):
    groups = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    for r in rows:
        if r["종료중심가정"]:
            groups[(r["학습구분"], r["관측근거"])][r["방법"]][r["가수"]].append(r)
    out = []
    for (split, kind), methods in groups.items():
        for metric in METRICS:
            scores = {}
            for method, artists in methods.items():
                per_artist = [
                    [r[metric] for r in shows if r[metric] is not None]
                    for shows in artists.values()
                ]
                if all(per_artist):
                    scores[method] = mean(mean(v) for v in per_artist)
            if scores:
                out.append(
                    {
                        "학습구분": split,
                        "관측근거": kind,
                        "지표": metric,
                        "가수수": len(methods[model.BASE]),
                        "회차수": sum(map(len, methods[model.BASE].values())),
                        **scores,
                        "기존대비결합_오차감소": scores[model.BASE]
                        - scores[model.COMBINED],
                        "후반선택대비결합_오차감소": scores[model.SELECT]
                        - scores[model.COMBINED],
                    }
                )
    return out


def plot_confirmed(curves, path):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt
    from matplotlib import font_manager

    days = defaultdict(list)
    for row in curves:
        if row["학습구분"] == "회고" and row["관측근거"] == "확인":
            days[(row["공연일"], row["가수"])].append(row)
    fonts = {f.name for f in font_manager.fontManager.ttflist}
    font = next(
        (f for f in ("AppleGothic", "Noto Sans CJK KR", "Malgun Gothic") if f in fonts),
        "sans-serif",
    )
    with plt.rc_context({"font.family": font, "axes.unicode_minus": False}):
        fig, axes = plt.subplots(
            1,
            len(days),
            figsize=(11, 3.9),
            sharey=True,
            squeeze=False,
            layout="constrained",
        )
        for ax, ((day, artist), values) in zip(axes[0], days.items()):
            for method, color, style in (
                (model.BASE, "#b16424", "--"),
                (model.COMBINED, "#067884", "-"),
            ):
                rows = [r for r in values if r["방법"] == method]
                x = [r["관측_KST"] for r in rows]
                if method == model.BASE:
                    ax.plot(
                        x,
                        [r["관측_pct"] for r in rows],
                        "o-",
                        markersize=3,
                        color="#292f3e",
                        label="공원 관측",
                        linewidth=1.3,
                    )
                ax.plot(
                    x,
                    [r["예측_pct"] for r in rows],
                    style,
                    color=color,
                    linewidth=2,
                    label="기존" if method == model.BASE else "결합 모델",
                )
            ax.set_title(f"{artist}  {day[5:].replace('-', '/')}")
            ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
            ax.xaxis.set_major_locator(mdates.MinuteLocator(byminute=(0, 30)))
            ax.set(ylim=(-4, 104), yticks=(0, 25, 50, 75, 90, 100))
            ax.grid(axis="y", alpha=0.2)
        axes[0, 0].set_ylabel("공원 인구 누적 순감소율 (%)")
        axes[0, -1].legend(loc="lower right")
        fig.supxlabel("확인 종료 이후 관측 시각 (KST)")
        fig.savefig(path, dpi=160)
        plt.close(fig)


def run(out=OUT):
    sessions = park.load_sessions(park.HISTORY)
    dates, parking, history = (
        nearby.calendar(),
        park.records(nearby.REFERENCE),
        model.end_history(),
    )
    rows, inputs, curves = [], [], []
    for (start, artist, tour), observations in sorted(
        prior.observations(sessions).items()
    ):
        day, kind = start.date().isoformat(), observations[0]["kind"]
        title, planned = model.notice(start, tour)
        if not title:
            raise ValueError(f"학습 전 공지의 공연 식별자 불일치 {day}")
        cutoff = start - timedelta(microseconds=1)
        earlier = any(
            s["available"] <= cutoff
            and park.artist_id(s["artist"]) != park.artist_id(artist)
            and park.normal(s["tour"]) != park.normal(tour)
            for s in sessions
        )
        anchor, end, clock_days = model.end_forecast(
            history, artist, tour, start, planned, title, cutoff
        )
        inputs.append(
            {
                "공연일": day,
                "가수": artist,
                "투어ID": tour,
                "공식시작_KST": start,
                "공지종료_KST": planned,
                "기준종료_KST": anchor,
                "예측종료_KST": end,
                "종료학습일": "|".join(clock_days),
                "시간순_인구예측가능": earlier,
                "관측근거": kind,
            }
        )
        splits = [("회고", None)] if kind != "예정기준" else []
        if earlier:
            splits.append(("시간순", cutoff))
        for split, as_of in splits:
            predictions, info = model.forecast(
                sessions,
                history,
                artist,
                tour,
                start,
                planned,
                title,
                as_of,
                dates,
                parking,
            )
            for obs in observations:
                for name, prediction in predictions.items():
                    row = {
                        "학습구분": split,
                        "관측근거": kind,
                        "공연일": day,
                        "가수": artist,
                        "투어ID": tour,
                        "종료중심가정": obs["central"],
                        "방법": name,
                        "공지종료_KST": planned,
                        "기준종료_KST": anchor,
                        "종료학습일": "|".join(info["종료학습_공연일"]),
                        "확인인구학습": "|".join(info["확인인구_학습회차"]),
                        "부분인구후보": "|".join(info["부분인구_학습일"]),
                        **score(prediction, obs),
                    }
                    rows.append(row)
                    if obs["central"]:
                        for minute, fraction in obs["curve"]:
                            when = obs["end"] + timedelta(minutes=minute)
                            elapsed = (when - prediction.end).total_seconds() / 60
                            curves.append(
                                {
                                    "학습구분": split,
                                    "관측근거": kind,
                                    "공연일": day,
                                    "가수": artist,
                                    "방법": name,
                                    "관측_KST": when,
                                    "관측_pct": 100 * fraction,
                                    "예측_pct": 100
                                    * park.fraction(prediction.marks, elapsed),
                                }
                            )
    out.mkdir(parents=True, exist_ok=True)
    for name, records in (
        ("가수동일가중_단계별오차", summary(rows)),
        ("공연별_예측과오차", rows),
        ("5분곡선_시계비교", curves),
        ("공연전_입력과가용범위", inputs),
    ):
        park.write_rows(out / f"{name}.csv", records)
    plot_confirmed(curves, out / "종료확인_3회_시계곡선.png")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=OUT)
    run(parser.parse_args().out)
