"""Compare the current model and partial-archive tail on the same complete observed sessions."""

from collections import defaultdict
from datetime import datetime
from pathlib import Path
from statistics import mean
import argparse

from . import archive_tail as archive
from . import (
    evaluate_unseen_tail as old,
    nearby_egress as nearby,
    unseen_artist as park,
)

PRIMARY = "확인종료_가수투어제외_회고"
LAST = "1129_조용필"
METRICS = (
    "50%_절대오차_분",
    "90%_절대오차_분",
    "50→90_절대오차_분",
    "5분곡선_MAE_pctp",
)
DEFAULT_OUT = park.DATA / "공개공연_후반검증"


def protocols(confirmed):
    for protocol, target, anchor, cutoff in old.cases(confirmed):
        yield PRIMARY if protocol == old.CONFIRMED else protocol, target, anchor, cutoff
    anchor = datetime(2026, 11, 29, 19, 10)
    points = park.read_observations(park.DATA / "1129_조용필_예정종료_검증전용.csv")
    marks, curve = park.observed_profile(points, anchor)
    start = datetime(2026, 11, 29, 17)
    yield (
        old.SCHEDULED,
        dict(
            show=LAST,
            artist="조용필",
            tour="PF301499",
            start=start,
            end=anchor,
            curve=curve,
            marks=marks,
        ),
        anchor,
        start,
    )


def partial_observations():
    """Observed outcomes only. Each scenario varies the uncertain end of the same show."""
    raw = defaultdict(list)
    for r in park.records(archive.ARCHIVE / "공연일_공원인구.csv"):
        low, high = float(r["최소인구"]), float(r["최대인구"])
        raw[r["공연일"]].append(
            (park.kst(r["기준시각_KST"]), low, high, (low + high) / 2)
        )
    for row in park.records(archive.ARCHIVE / "현장시간근거.csv"):
        if not row["현장소요_하한참고_분"]:
            continue
        day, artist, tour = row["공연일"], row["가수"], row["투어ID"]
        start = park.kst(day + " " + row["공식시작_KST"])
        low, high = int(row["현장소요_하한참고_분"]), int(row["현장소요_상한참고_분"])
        for duration in range(low - 10, high + 11, 5):
            anchor = start + archive.FIVE * (duration // 5)
            # Three-observation median and 60–90 min floor use only recorded timestamps.
            outcome = park.cp.observed_curve(sorted(raw[day]), anchor, 90)
            curve = [(m, v) for m, v, _ in outcome["curve"]]
            t50, t90 = (park.cp.time_to(curve, q) for q in (0.5, 0.9))
            if outcome["drop"] <= 0 or t50 is None or t90 is None:
                raise ValueError(f"부분 관측 채점 불가 {day} {anchor}")
            yield dict(
                start=start, artist=artist, tour=tour, end=anchor, curve=curve,
                obs50=t50, obs90=t90, central=duration == (low + high) / 2,
            )


def partial_holdouts(confirmed, dates, parking):
    """Exploratory only: score at recorded instants and vary the unknown end independently."""
    output = []
    for s in partial_observations():
        artist, tour, start, anchor = s["artist"], s["tour"], s["start"], s["end"]
        labels = archive.archive_labels(artist, tour)
        baseline, bounds, used = nearby.predict(
            confirmed, artist, tour, start, anchor, None, dates, parking
        )
        n = len({park.artist_id(r["artist"]) for r in confirmed if r["show"] in used})
        revised, _ = archive.apply(baseline, bounds, labels, n)
        t50, t90, curve = s["obs50"], s["obs90"], s["curve"]
        for name, marks in (("기존", baseline), ("보조학습", revised)):
            output.append({
                "공연일": start.date().isoformat(),
                "가수": artist,
                "방법": name,
                "가정종료_KST": anchor,
                "중앙시나리오": s["central"],
                "실제채점시점수": len(curve),
                "확인종료_학습회차": "|".join(used),
                "보조학습_공연일": "|".join(sorted({r["공연일"] for r in labels}))
                if name == "보조학습" else "",
                **dict(zip(METRICS, (
                    abs(marks[4] - t50), abs(marks[8] - t90),
                    abs(marks[8] - marks[4] - t90 + t50), park.curve_mae(marks, curve),
                ))),
            })
    return output


def plot(curves, out):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager

    font = next(
        (
            f
            for f in ("AppleGothic", "Noto Sans CJK KR", "Malgun Gothic")
            if f in {entry.name for entry in font_manager.fontManager.ttflist}
        ),
        "sans-serif",
    )
    with plt.rc_context({"font.family": font, "axes.unicode_minus": False}):
        fig, axes = plt.subplots(
            2, 2, figsize=(10, 6.6), sharex=True, sharey=True, layout="constrained"
        )
        confirmed = [r for r in curves if r["검증"] == PRIMARY]
        last = [r for r in curves if r["회차"] == LAST and r["검증"] == old.SCHEDULED]
        subset = confirmed + last
        for ax, show in zip(axes.flat, dict.fromkeys(r["회차"] for r in subset)):
            for method, color, style in [
                ("기존", "#b05f21", "--"),
                ("보조학습", "#167477", "-"),
            ]:
                pts = [r for r in subset if r["회차"] == show and r["방법"] == method]
                x = [r["관측기준후_분"] for r in pts]
                if method == "기존":
                    ax.plot(
                        x,
                        [r["관측_pct"] for r in pts],
                        color="#25354d",
                        marker="o",
                        markersize=3.5,
                        linewidth=1,
                        label="공원 관측",
                    )
                ax.plot(
                    x,
                    [r["예측_pct"] for r in pts],
                    style,
                    color=color,
                    linewidth=2,
                    label=method,
                )
            ax.set_title(
                f"{show[:2]}/{show[2:4]} {show[5:]} · "
                + ("예정 종료 기준" if show == LAST else "확인 종료 기준")
            )
            ax.set_xticks(range(0, 91, 15))
            ax.set_yticks([0, 25, 50, 75, 90, 100])
            ax.grid(axis="y", alpha=0.2)
        axes[0, 0].legend(loc="lower right", fontsize=9)
        fig.supxlabel("종료 기준 이후 경과 시간(분)")
        fig.supylabel("올림픽공원 인구 누적 순감소율(%)")
        fig.savefig(out / "공연별_공원감소곡선.png", dpi=160)
        plt.close(fig)


def run(out):
    confirmed = park.load_sessions(park.HISTORY)
    dates, parking = nearby.calendar(), park.records(nearby.REFERENCE)
    rows, curves = [], []
    for protocol, target, anchor, cutoff in protocols(confirmed):
        artist, tour = target["artist"], target["tour"]
        baseline, bounds, used = nearby.predict(
            confirmed, artist, tour, target["start"], anchor, cutoff, dates, parking
        )
        eligible = [s for s in confirmed if s["show"] in used]
        labels = archive.archive_labels(artist, tour, cutoff)
        count = len({park.artist_id(s["artist"]) for s in eligible})
        assert all(
            park.artist_id(s["artist"]) != park.artist_id(artist)
            and park.normal(s["tour"]) != park.normal(tour)
            for s in eligible
        )
        assert all(
            park.artist_id(r["가수"]) != park.artist_id(artist)
            and park.normal(r["투어ID"]) != park.normal(tour)
            for r in labels
        )
        offset = (target["end"] - anchor).total_seconds() / 60
        obs50, obs90 = (target["marks"][i] for i in (4, 8))
        for method in ("기존", "보조학습", "보조폭_최소", "보조폭_최대"):
            scenario = {
                "보조학습": "median",
                "보조폭_최소": "low",
                "보조폭_최대": "high",
            }.get(method)
            marks = (
                archive.apply(baseline, bounds, labels, count, scenario)[0]
                if scenario
                else baseline
            )
            errors = [
                marks[4] - offset - obs50,
                marks[8] - offset - obs90,
                (marks[8] - marks[4]) - (obs90 - obs50),
            ]
            rows.append(
                {
                    "검증": protocol,
                    "회차": target["show"],
                    "가수": artist,
                    "방법": method,
                    "예측기준_KST": anchor,
                    "관측기준_KST": target["end"],
                    "50%_관측_분": obs50,
                    "50%_예측_분": marks[4],
                    "90%_관측_분": obs90,
                    "90%_예측_분": marks[8],
                    "50%_예측빼기실측_분": errors[0],
                    "90%_예측빼기실측_분": errors[1],
                    **dict(
                        zip(
                            METRICS,
                            [
                                *map(abs, errors),
                                park.curve_mae(marks, target["curve"], offset),
                            ],
                        )
                    ),
                    "확인종료_학습회차": "|".join(used),
                    "보조학습_공연일": "|".join(sorted({r["공연일"] for r in labels}))
                    if scenario
                    else "",
                    "관측시점수": len(target["curve"]),
                }
            )
            if method in ("기존", "보조학습"):
                for m, observed in target["curve"]:
                    curves.append(
                        dict(
                            검증=protocol,
                            회차=target["show"],
                            방법=method,
                            관측기준후_분=m,
                            관측_pct=100 * observed,
                            예측_pct=100 * park.fraction(marks, m + offset),
                        )
                    )
    summaries = []
    for protocol in dict.fromkeys(r["검증"] for r in rows):
        subset = [r for r in rows if r["검증"] == protocol]
        for metric in METRICS:
            scores = {}
            for method in ("기존", "보조학습", "보조폭_최소", "보조폭_최대"):
                artists = defaultdict(list)
                for r in subset:
                    if r["방법"] == method:
                        artists[r["가수"]].append(r[metric])
                scores[method] = mean(mean(v) for v in artists.values())
            summaries.append(
                dict(
                    검증=protocol,
                    가수수=len(artists),
                    회차수=len(subset) // 4,
                    지표=metric,
                    **scores,
                    오차감소=scores["기존"] - scores["보조학습"],
                )
            )
    out.mkdir(parents=True, exist_ok=True)
    for name, records in [
        ("회차별검증", rows),
        ("가수동일가중_요약", summaries),
        ("5분곡선", curves),
        ("보조학습_종료민감도", archive.archive_labels()),
    ]:
        park.write_rows(out / f"{name}.csv", records)
    park.write_rows(
        out / "추가가수_부분관측_참고검증.csv",
        partial_holdouts(confirmed, dates, parking),
    )
    plot(curves, out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    run(args.out)
