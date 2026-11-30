"""Search matched floor-release plans for the two archived KSPO DOME concert layouts."""

import argparse
import csv
import itertools
import math
import os
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import venue_plan as vp
from .compare_population import egress

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data/processed/real"
OUTPUT = ROOT / "data/processed/venue/층별시차"
SCENARIOS = {"J1120": "로이킴", "R1120": "로이킴", "J1127": "조용필", "R1127": "조용필"}
FLOORS = ("플로어_분", "2층_분", "3층_분")
QUEUE, DURATION, WAIT, T90 = vp.METRICS
BUDGETS = (30, 60, 120)
PLANS = tuple(
    p for p in itertools.product([i / 2 for i in range(11)], repeat=3) if min(p) == 0
)


def simulate(scenario_key):
    params = egress.load_params(DATA / "params.json")
    net = egress.load_network(DATA)
    scenario = params["scenarios"][scenario_key]

    def run(net, params, sc):
        result = egress.simulate(net, params, sc)
        assert math.isclose(
            sum(result.door_counts.values()), scenario["관객_수"], abs_tol=1e-5
        )
        return result

    base = {
        p: vp.metrics(
            run(
                net, params, {**scenario, "premove_profile": p, "구역_출발_지연_분": {}}
            )
        )
        for p in vp.PROFILES
    }
    rows = []
    for plan in PLANS:
        if any(plan):
            delays = {f"Z{i}-": d for i, d in enumerate(plan, 1) if d}
            pairs = vp.compare(run, net, params, scenario, delays, base)["조건별"]
        else:
            pairs = [
                {"출발분포": p, "준수율": r, "기본": base[p], "시차": base[p]}
                for p, r in itertools.product(vp.PROFILES, vp.COMPLIANCE)
            ]
        for pair in pairs:
            row = {
                "공연": SCENARIOS[scenario_key],
                "모델": scenario_key,
                "관객_명": scenario["관객_수"],
                **dict(zip(FLOORS, plan)),
                "출발분포": pair["출발분포"],
                "준수율": pair["준수율"],
            }
            for metric in vp.METRICS:
                before, after = pair["기본"][metric], pair["시차"][metric]
                row.update(
                    {
                        f"기본_{metric}": before,
                        f"시차_{metric}": after,
                        f"변화_{metric}": after - before,
                    }
                )
            rows.append(row)
    return rows


def summarize(group):
    congested = [r for r in group if r[f"기본_{QUEUE}"] > 0]
    assert len(group) == 12 and len(congested) == 6
    first = group[0]
    out = {k: first[k] for k in ("공연", *FLOORS)}
    for metric in vp.METRICS:
        changes = [r[f"변화_{metric}"] for r in group]
        out[f"최소변화_{metric}"] = min(changes)
        out[f"최대변화_{metric}"] = max(changes)
    reductions = [-r[f"변화_{QUEUE}"] / r[f"기본_{QUEUE}"] * 100 for r in congested]
    out["기본정체_최소감소율_pct"] = min(reductions)
    out["기본정체_평균감소율_pct"] = sum(reductions) / len(reductions)
    out["기본정체_최대줄감소_조건수"] = sum(gain > 0 for gain in reductions)
    out["대기지표_악화조건수"] = sum(
        any(r[f"변화_{k}"] > 0 for k in (QUEUE, DURATION, WAIT)) for r in group
    )
    return out


def choose(candidates, budget, *, length_first=False):
    feasible = [
        c
        for c in candidates
        if (c["대기지표_악화조건수"] == 0 or length_first)
        and c[f"최대변화_{QUEUE}"] <= 0
        and c[f"최대변화_{WAIT}"] <= 0
        and c["기본정체_최소감소율_pct"] > 0
        and c[f"최대변화_{T90}"] <= budget
    ]

    def rank(c):
        plan = tuple(c[f] for f in FLOORS)
        return (-c["기본정체_최소감소율_pct"], c[f"최대변화_{T90}"], sum(plan), plan)

    return min(feasible, key=rank, default=None), len(feasible)


def save(path, rows):
    with NamedTemporaryFile(
        "w", dir=path.parent, encoding="utf-8-sig", newline="", delete=False
    ) as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    os.replace(handle.name, path)


def plot_tradeoffs(output, summary, selected):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    from matplotlib.lines import Line2D

    available = {f.name for f in font_manager.fontManager.ttflist}
    font = next(
        (
            f
            for f in (
                "Apple SD Gothic Neo",
                "Malgun Gothic",
                "Noto Sans CJK KR",
                "NanumGothic",
            )
            if f in available
        ),
        "sans-serif",
    )
    with plt.rc_context(
        {"font.family": font, "axes.unicode_minus": False, "font.size": 11}
    ):
        fig, axes = plt.subplots(1, 2, figsize=(9, 4.7), sharex=True, sharey=True)
        for ax, artist in zip(axes, dict.fromkeys(SCENARIOS.values())):
            candidates = [
                row
                for row in summary
                if row["공연"] == artist and row[f"최대변화_{T90}"] <= 120
            ]
            for row in candidates:
                ok = row["대기지표_악화조건수"] == 0
                ax.scatter(
                    row[f"최대변화_{T90}"],
                    row["기본정체_최소감소율_pct"],
                    s=17,
                    c="#167267" if ok else "#9b9fa8",
                    alpha=0.75,
                    edgecolors="none",
                )
            best = next(
                r for r in selected if r["공연"] == artist and r["허용지연_초"] == 60
            )
            if best["조건충족_운영안수"]:
                ax.scatter(
                    best[f"최대변화_{T90}"],
                    best["기본정체_최소감소율_pct"],
                    s=140,
                    c="#d64f21",
                    marker="*",
                    edgecolors="white",
                    linewidth=0.6,
                    zorder=4,
                )
            ax.axvline(60, color="#b74a31", linestyle="--", linewidth=1)
            ax.axhline(0, color="#3d4650", linewidth=0.8)
            ax.set(
                title=artist,
                xlim=(-5, 125),
                xticks=[0, 30, 60, 90, 120],
                xlabel="12개 조건 중 가장 큰 90% 통과 지연 (초)",
            )
            ax.set_axisbelow(True)
            ax.grid(axis="y", color="#dddddd", linewidth=0.6)
            ax.spines[["top", "right"]].set_visible(False)
        axes[0].set_ylabel("정체 6개 조건 중 가장 작은 최대 줄 감소율 (%)")
        handles = [
            Line2D([], [], marker=m, linestyle="", color=c, label=t, markersize=z)
            for m, c, t, z in [
                ("o", "#167267", "대기 지표 악화 없음", 6),
                ("o", "#9b9fa8", "대기 지표 악화 있음", 6),
                ("*", "#d64f21", "60초 기준 선정안", 11),
            ]
        ]
        fig.legend(
            handles=handles,
            loc="lower center",
            ncol=3,
            frameon=False,
            bbox_to_anchor=(0.5, 0.01),
        )
        fig.subplots_adjust(bottom=0.24, wspace=0.12)
        fig.suptitle("층별 시차에 따른 대기열 감소와 퇴장 지연", fontsize=16)
        fig.savefig(
            output / "운영안_비교.png", dpi=175, bbox_inches="tight", facecolor="white"
        )
        plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=OUTPUT)
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=4)
    args = parser.parse_args()
    if args.workers == 1:
        runs = list(map(simulate, SCENARIOS))
    else:
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            runs = list(pool.map(simulate, SCENARIOS))
    rows = list(itertools.chain.from_iterable(runs))
    groups = defaultdict(list)
    for r in rows:
        groups[(r["공연"], *(r[k] for k in FLOORS))].append(r)
    assert len(rows) == 24 * len(PLANS) and len(groups) == len(PLANS) * 2
    summary = [summarize(group) for group in groups.values()]
    selected = []
    length_first_rows = []
    for artist in dict.fromkeys(SCENARIOS.values()):
        candidates = [c for c in summary if c["공연"] == artist]
        for budget in BUDGETS:
            for relaxed, target in ((False, selected), (True, length_first_rows)):
                best, count = choose(candidates, budget, length_first=relaxed)
                chosen = best or next(
                    c for c in candidates if not any(c[k] for k in FLOORS)
                )
                target.append(
                    {
                        "허용지연_초": budget,
                        "조건충족_운영안수": count,
                        "선정": "시차 운영" if best else "조건충족안 없음·기본 운영",
                        **chosen,
                    }
                )
    args.out.mkdir(parents=True, exist_ok=True)
    save(args.out / "조건별_운영안비교.csv", rows)
    save(args.out / "운영안별_민감도.csv", summary)
    save(args.out / "허용지연별_선정.csv", selected)
    save(args.out / "최대줄우선_선정.csv", length_first_rows)
    plot_tradeoffs(args.out, summary, selected)
    for r in selected:
        print(
            r["공연"],
            r["허용지연_초"],
            [r[k] for k in FLOORS],
            r["조건충족_운영안수"],
            round(r["기본정체_최소감소율_pct"], 2),
            r[f"최대변화_{T90}"],
        )


if __name__ == "__main__":
    main()
