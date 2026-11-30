"""Replay the pre-show, unseen-artist model on the final Cho Yong-pil concert."""

import argparse
from datetime import datetime, timedelta
from pathlib import Path

from . import compare_cho_weekend as weekend
from . import compare_population as cp
from . import end_history
from . import nearby_egress as nearby
from . import tour_population_curve as tour
from . import unseen_artist as unseen

SHOW = "1129_조용필"
ARTIST = "조용필"
START = datetime(2026, 11, 29, 17)
TRANSFER = "가수 제외 · 공원 인구"
ADJUSTED = "가수 제외 · 출차와 주변 공연 보정"


def from_marks(marks):
    knots = [(0, 0)] + [(m, q / 100) for m, q in zip(marks, unseen.LEVELS)]
    return tour.model(knots, [marks[4], marks[8]])


def unseen_forecasts(tour_id, end):
    sessions = unseen.load_sessions(
        unseen.HISTORY, exclude_artist=ARTIST, exclude_tour=tour_id
    )
    parking = nearby.eligible_reference(
        unseen.records(nearby.REFERENCE), ARTIST, tour_id, START
    )
    marks, _, used = unseen.fit(sessions, ARTIST, tour_id, START)
    retained_days = {s["start"].date() for s in sessions if s["show"] in used} | {
        START.date()
    }
    dates = {d: v for d, v in nearby.calendar().items() if d in retained_days}
    if dates.keys() != retained_days:
        raise ValueError("주변 공연 일정 누락")
    adjusted, _, others = nearby.predict(
        sessions, ARTIST, tour_id, START, end, START, dates, parking
    )
    if others != used:
        raise ValueError("비교 모델 간 인구 학습 회차 불일치")
    return {TRANSFER: from_marks(marks), ADJUSTED: from_marks(adjusted)}, used, parking


def frozen_forecasts(tour_id, end):
    p = weekend.PRED / f"{SHOW}.json"
    base = weekend.frozen(p, SHOW, START)
    frozen = weekend.frozen(tour.FILE, SHOW, START)
    if (
        frozen["투어ID"] != tour_id
        or unseen.kst(frozen["공식예정종료_KST"]) != end
        or frozen["기존예측_SHA256"] != weekend.tail.digest(p)
        or any(
            unseen.kst(r["마지막사용자료_조회시각_KST"])
            >= unseen.kst(frozen["고정_시각"])
            for r in frozen["학습"]
        )
    ):
        raise ValueError("사전 예측의 기준 시각·해시·학습 이력 불일치")
    model = tour.baseline(weekend.tail.uniform(base))
    if model["곡선"] != [tuple(pt) for pt in frozen["예측"][tour.BASE]["곡선"]]:
        raise ValueError("기존 모델의 저장 곡선 불일치")
    return {tour.BASE: model, tour.TOUR: frozen["예측"][tour.TOUR]}, base, frozen


def plot(path, rows, models):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    from matplotlib.ticker import MultipleLocator

    font = next(
        (
            f
            for f in ("AppleGothic", "Noto Sans CJK KR", "Malgun Gothic")
            if f in {v.name for v in font_manager.fontManager.ttflist}
        ),
        None,
    )
    with plt.rc_context(
        {"font.family": font or "sans-serif", "axes.unicode_minus": False}
    ):
        fig, ax = plt.subplots(figsize=(8.2, 4.7), layout="constrained")
        x = [r["예정종료후_분"] for r in rows]
        series = [
            (tour.BASE, "기존 균등 출발", "#757b82", "--"),
            (ADJUSTED, "조용필 제외 · 후반 보정", "#a55232", "-"),
            (TRANSFER, "조용필 제외 · 로이킴만", "#62478b", ":"),
            (tour.TOUR, "같은 투어 · 27·28일", "#207d78", "-."),
        ]
        for name, label, color, style in series:
            curve = models[name]["곡선"]
            ax.plot(
                range(91),
                [100 * cp.model_frac_at(curve, m) for m in range(91)],
                label=label,
                color=color,
                linestyle=style,
                linewidth=2,
            )
        ax.plot(
            x,
            [r["관측_순감소율_pct"] for r in rows],
            color="#192b40",
            marker="o",
            markersize=4,
            linewidth=2,
            label="올림픽공원 5분 관측",
        )
        ax.set(
            title="11월 29일 조용필 공연일의 공원 인구 순감소",
            xlabel="공식 예정 종료 19:10 이후 경과 시간(분)",
            ylabel="누적 순감소율(%)",
            xlim=(0, 90),
            ylim=(-3, 104),
        )
        ax.xaxis.set_major_locator(MultipleLocator(10))
        ax.grid(axis="y", alpha=0.22)
        ax.legend(loc="lower right", fontsize=9)
        fig.savefig(path, dpi=160)
        plt.close(fig)


def run(workspace, out):
    tour_id, end = end_history.target_session(
        unseen.records(unseen.ROOT / "data/raw/kopis_v1/kspo_dome_sessions.csv"),
        START,
        ARTIST,
    )
    models, used, parking = unseen_forecasts(tour_id, end)
    saved, base, frozen = frozen_forecasts(tour_id, end)
    models = {tour.BASE: saved[tour.BASE], **models, tour.TOUR: saved[tour.TOUR]}
    # Load the held-out performance only after every prediction curve is determined.
    raw = workspace / "work/cho_weekend"
    points = weekend.observations(raw, SHOW)[0]
    obs, missing = weekend.population_outcome(points, end)
    if (
        missing
        or not obs
        or obs["drop"] <= 0
        or any(t is None for t in obs["crossings"].values())
    ):
        raise ValueError("채점에 필요한 전체 5분 관측 또는 감소 시각 누락")
    scores = tour.compare(models, end, obs)
    for r in scores:
        name = r["방법"]
        r["산출방식"] = "사전 저장" if name in saved else "사후 재현"
        r["사전고정_KST"] = {
            tour.BASE: base["고정_시각"],
            tour.TOUR: frozen["고정_시각"],
        }.get(name)
        r["예측기준_KST"] = str(end)
        r["인구학습회차"] = (
            "|".join(used)
            if name not in saved
            else (
                "|".join(s["회차"] for s in frozen["학습"]) if name == tour.TOUR else ""
            )
        )
        r["출차참고회차수"] = len(parking) if name == ADJUSTED else None
        r["출차참고가수수"] = (
            len({unseen.artist_id(s["가수"]) for s in parking})
            if name == ADJUSTED
            else None
        )
    curves = [
        {
            "시각_KST": str(end + timedelta(minutes=m)),
            "예정종료후_분": m,
            "관측_순감소율_pct": f * 100,
            **{
                name: 100 * cp.model_frac_at(model["곡선"], m)
                for name, model in models.items()
            },
        }
        for m, f, _ in obs["curve"]
    ]
    out.mkdir(exist_ok=True, parents=True)
    unseen.write_rows(out / "29일_가수제외_모델비교.csv", scores)
    unseen.write_rows(out / "29일_가수제외_5분곡선.csv", curves)
    plot(out / "29일_가수제외_예측과실측.png", curves, models)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=unseen.ROOT.parents[2])
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    run(
        args.workspace,
        args.out or args.workspace / "outputs/2026-11-28_29_조용필_실측검증",
    )
