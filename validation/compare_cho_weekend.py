"""11/28·29 사전 고정 예측을 공식 예정 종료 기준으로 같은 공원 관측에 대조한다."""

import argparse
from bisect import bisect_left
import csv
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path

if __package__:
    from . import (
        cho_population_tail as tail,
        compare_population as cp,
        parking_forecast as pf,
        tour_population_curve as tour,
    )
else:
    import cho_population_tail as tail
    import compare_population as cp
    import parking_forecast as pf
    import tour_population_curve as tour

ROOT = Path(__file__).resolve().parents[1]
PRED = ROOT / "validation/predictions"
SHOWS = ("1128_조용필", "1129_조용필")
FIVE = timedelta(minutes=5)
OFFICIAL = "공식 예정 종료"
ALTERNATE = "이전 회차 보정 종료"
FMT = cp.TIME_FMT


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def write_csv(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)


def observations(raw, show):
    folder = raw / show
    manifest = folder / "sources.json"
    sources = read_json(manifest) if manifest.exists() else []
    population, stock = {}, {}
    cross = {}
    for source in sources:
        name = source["local"]
        path = folder / source.get("stored", name)
        content = path.read_bytes()
        if (
            hashlib.sha1(f"blob {len(content)}\0".encode() + content).hexdigest()
            != source["blob"]
        ):
            raise ValueError(f"원본 해시 불일치 {name}")
        if not name.endswith(".csv"):
            continue
        for row in read_csv(path):
            if row["status"] != "ok":
                continue
            fetched = datetime.fromisoformat(row["fetched_at_kst"])
            if name.endswith(".parking.csv"):
                value = int(row["parking_sum"])
                if value < 0:
                    raise ValueError(f"음수 주차 잔량 {fetched}")
                # Overlapping collectors can return different stock in the same second.
                # An ambiguous observation also blocks interpolation across it.
                stock[fetched] = value if stock.get(fetched, value) == value else None
                continue
            if row["area_cd"] != "POI127" or not row["ppltn_time"]:
                continue
            t = datetime.fromisoformat(row["ppltn_time"])
            lo, hi = float(row["ppltn_min"]), float(row["ppltn_max"])
            if t.minute % 5 or t.second or not 0 <= lo <= hi or fetched < t:
                raise ValueError(f"기준시각·인구 범위 확인 필요 {t}")
            payload = (lo, hi, row["replace_yn"])
            provider = "team" if name.startswith("team-") else "collector"
            by_provider = cross.setdefault(t, {})
            if provider not in by_provider or fetched > by_provider[provider][0]:
                by_provider[provider] = (fetched, payload)
            if t not in population or fetched > population[t][0]:
                population[t] = (fetched, payload)
    shared = [d for d in cross.values() if len(d) == 2]
    differences = sum(d["team"][1] != d["collector"][1] for d in shared)
    points = [
        (t, lo, hi, (lo + hi) / 2) for t, (_, (lo, hi, _)) in sorted(population.items())
    ]
    return points, stock, len(shared), differences, sources


def population_outcome(points, origin):
    # 3점 중앙값에 필요한 양쪽 인접 시각을 포함한다. 부분 꼬리에서 바닥값이 바뀌는 것을 방지한다.
    needed = {origin + FIVE * i for i in range(-1, 20)}
    have = {p[0] for p in points}
    missing = sorted(needed - have)
    if missing:
        return None, missing
    obs = cp.observed_curve(points, origin, 90)
    curve = [(minutes, fraction) for minutes, fraction, _ in obs["curve"]]
    crossings = {
        level: cp.time_to(curve, level / 100) if obs["drop"] > 0 else None
        for level in (50, 90)
    }
    return {**obs, "crossings": crossings}, []


def stock_curve(stock, origin):
    times = sorted(stock)

    def at(t):
        i = bisect_left(times, t)
        if i < len(times) and times[i] == t:
            return stock[t]
        if not 0 < i < len(times):
            return None
        a, b = times[i - 1 : i + 1]
        if b - a > timedelta(minutes=4) or stock[a] is None or stock[b] is None:
            return None
        return stock[a] + (stock[b] - stock[a]) * (t - a) / (b - a)

    boundaries = [at(origin + FIVE * i) for i in range(37)]
    return [
        {
            "구간시작_KST": (origin + FIVE * i).strftime(FMT),
            "구간끝_KST": (origin + FIVE * (i + 1)).strftime(FMT),
            "시작잔량_보간": a,
            "끝잔량_보간": b,
            "순감소_대": None if a is None or b is None else a - b,
        }
        for i, (a, b) in enumerate(zip(boundaries, boundaries[1:]))
    ]


def frozen(path, show, start):
    record = read_json(path)
    if (
        record.get("회차") != show
        or datetime.fromisoformat(record["고정_시각"]) >= start
    ):
        raise ValueError(f"사전 고정 회차를 확인할 수 없습니다 {path.name}")
    return record


def clock(t):
    if t is None:
        return None
    nearest_second = t.replace(microsecond=0) + timedelta(
        seconds=int(t.microsecond >= 500000)
    )
    return nearest_second.isoformat(sep=" ", timespec="seconds")


def analyze(show, raw, exit_dir):
    start = datetime.fromisoformat(
        read_json(ROOT / "validation/shows.json")[show]["시작"]
    )
    original = frozen(PRED / f"{show}.json", show, start)
    parking_source = (
        original
        if "출차_예측" in original
        else frozen(PRED / f"{show}.parking.json", show, start)
    )
    parking = parking_source["출차_예측"]
    origin = datetime.fromisoformat(parking["예정종료_KST"])
    anchors = [(OFFICIAL, origin, original["고정_시각"])]
    alternative = PRED / f"{show}.end.json"
    if alternative.exists():
        alt = frozen(alternative, show, start)
        if datetime.fromisoformat(alt["공식예정종료_KST"]) != origin:
            raise ValueError("공식 예정 종료 기준이 다릅니다.")
        anchors.append(
            (
                ALTERNATE,
                datetime.fromisoformat(alt["보정예측종료_KST"]),
                alt["고정_시각"],
            )
        )
    points, stock, shared, diff, sources = observations(raw, show)
    obs, missing = population_outcome(points, origin)
    minute_source = exit_dir / f"{show}.csv" if exit_dir else None
    has_exits = minute_source is not None and minute_source.is_file()
    counts, covered = (
        pf.observed_window(minute_source, origin) if has_exits else ([], 0)
    )
    actual_ranges = pf.observed_ranges(counts)
    population_rows, parking_rows = [], []
    for anchor_name, anchor, stamp in anchors:
        for condition in original["조건"]:
            for level in (50, 90):
                expected = anchor + timedelta(minutes=condition[f"{level}%_빠진_분"])
                offset = obs["crossings"][level] if obs else None
                actual = (
                    origin + timedelta(minutes=offset) if offset is not None else None
                )
                population_rows.append(
                    {
                        "회차": show,
                        "예측종료기준": anchor_name,
                        "예측기준_KST": clock(anchor),
                        "사전고정_KST": stamp,
                        "조건": condition["이름"],
                        "수준_pct": level,
                        "예측_KST": clock(expected),
                        "공식기준_관측_KST": clock(actual),
                        "예측빼기관측_분": round(
                            (expected - actual).total_seconds() / 60, 2
                        )
                        if actual
                        else None,
                        "관측상태": "공원 순감소"
                        if actual
                        else ("감소 미확인" if obs else "수집 대기·관측 부족"),
                    }
                )
        # 기준을 바꾼 대안도 같은 공식 종료 후 180분에 관측된 피크와 비교한다.
        for condition in parking["조건"]:
            for method in pf.METHODS:
                spans = condition[method]["피크_구간_분"]
                offset = (anchor - origin).total_seconds() / 60
                moved = [[left + offset, right + offset] for left, right in spans]
                if any(v % 5 for pair in moved for v in pair):
                    raise ValueError("출차 피크가 공통 5분 경계와 일치하지 않습니다.")
                first, nearest = pf.differences(
                    [[int(left), int(right)] for left, right in moved], actual_ranges
                )
                parking_rows.append(
                    {
                        "회차": show,
                        "예측종료기준": anchor_name,
                        "조건": condition["이름"],
                        "방식": method,
                        "사전고정_KST": stamp
                        if anchor_name == ALTERNATE
                        else parking_source["고정_시각"],
                        "예측피크_KST": pf.bands(anchor, spans),
                        "관측피크_KST": pf.bands(origin, actual_ranges),
                        "첫피크_예측빼기관측_분": first,
                        "동률포함_최소시차_분": nearest,
                        "관측_분": covered,
                        "관측상태": "수록"
                        if actual_ranges
                        else ("출차 0대" if counts else "출차 원표 미확인·불완전"),
                    }
                )
    curve_path = ROOT / f"data/processed/parking/event_curves_2025/{show}_사전출차.csv"
    if curve_path.is_file():
        saved = read_csv(curve_path)
        if any(
            datetime.fromisoformat(r["계산시각_KST"]).replace(tzinfo=None) >= start
            for r in saved
        ):
            raise ValueError("출차 곡선이 공연 전에 저장되지 않았습니다.")
        case_end = datetime.fromisoformat(saved[0]["예측기준종료_KST"])
        # 고정 곡선의 피크를 동일 공식 관측 창에 대조. 별도의 총량 채점은 자기 창에서만 수행.
        ranges = pf.observed_ranges([int(r["공동피크"]) for r in saved])
        shift = (case_end - origin).total_seconds() / 60
        if shift % 5 or len(saved) != 36:
            raise ValueError("고정 출차 곡선의 시간 범위를 확인하세요.")
        first, nearest = pf.differences(
            [[left + int(shift), right + int(shift)] for left, right in ranges],
            actual_ranges,
        )
        parking_rows.append(
            {
                "회차": show,
                "예측종료기준": ALTERNATE,
                "조건": "유사 공연 5분 사전 곡선",
                "방식": "입차 관측 없이 피크 조정",
                "사전고정_KST": saved[0]["계산시각_KST"],
                "예측피크_KST": pf.bands(case_end, ranges),
                "관측피크_KST": pf.bands(origin, actual_ranges),
                "첫피크_예측빼기관측_분": first,
                "동률포함_최소시차_분": nearest,
                "관측_분": covered,
                "관측상태": "수록"
                if actual_ranges
                else ("출차 0대" if counts else "출차 원표 미확인·불완전"),
            }
        )
    return dict(
        origin=origin,
        points=points,
        missing=missing,
        obs=obs,
        shared=shared,
        differences=diff,
        sources=sources,
        stock=stock,
        proxy=stock_curve(stock, origin),
        population=population_rows,
        parking=parking_rows,
    )


def display(value):
    return value[11:19] if value else "미확인"


def graph(path, day, data):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.dates as mdates
    from matplotlib import font_manager

    font = next(
        (
            f
            for f in ("AppleGothic", "Noto Sans CJK KR", "Malgun Gothic")
            if f in {v.name for v in font_manager.fontManager.ttflist}
        ),
        None,
    )
    cond = read_json(PRED / f"{day}.json")["조건"]
    origin = data["origin"]
    with plt.rc_context(
        {"font.family": font or "DejaVu Sans", "axes.unicode_minus": False}
    ):
        fig, ax = plt.subplots(figsize=(8.6, 4.6))
        for c, label in zip(
            cond,
            ["Base uniform", "Calibrated uniform", "Calibrated centered", "Congestion"],
        ):
            values = c["곡선_분별_누적비율"]
            ax.plot(
                [origin + timedelta(minutes=m) for m in range(91)],
                [100 * values[min(m, len(values) - 1)] for m in range(91)],
                label=c["이름"] if font else label,
                lw=1.6,
                alpha=0.8,
            )
        if day == tail.SHOW and tail.FILE.is_file():
            adjusted = read_json(tail.FILE)["후반보정_누적곡선_경과분_비율"]
            ax.plot(
                [origin + timedelta(minutes=m) for m in range(91)],
                [100 * cp.model_frac_at(adjusted, m) for m in range(91)],
                label="균등 출발·후반 속도 보정" if font else "Slower late decline",
                color="#8c4059",
                lw=2.1,
                ls="--",
            )
        if day == tail.SHOW and tour.FILE.is_file():
            fitted = read_json(tour.FILE)["예측"][tour.TOUR]["곡선"]
            ax.plot(
                [origin + timedelta(minutes=m) for m, _ in fitted],
                [100 * f for _, f in fitted],
                label="같은 투어의 5분 곡선" if font else "Previous shows in tour",
                color="#006b53",
                lw=2,
                ls="-.",
            )
        curve = data["obs"]["curve"]
        ax.plot(
            [origin + timedelta(minutes=m) for m, _, _ in curve],
            [100 * f for _, f, _ in curve],
            color="#152c39",
            marker="o",
            ms=4,
            lw=2.4,
            label="올림픽공원 인구 순감소" if font else "Park population decline",
        )
        for level in (50, 90):
            t = data["obs"]["crossings"][level]
            if t is not None:
                ax.scatter(
                    origin + timedelta(minutes=t),
                    level,
                    s=55,
                    facecolor="white",
                    edgecolor="#152c39",
                    zorder=6,
                )
        ax.set(
            title=f"{origin:%Y-%m-%d}  "
            + (
                "공식 예정 종료 기준 공원 인구 순감소"
                if font
                else "Park population decline from scheduled end"
            ),
            xlabel="KST",
            ylabel="누적 비율 (%)" if font else "Cumulative (%)",
            ylim=(-3, 104),
        )
        ax.set_xlim(origin, origin + timedelta(minutes=90))
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
        ax.grid(alpha=0.2)
        ax.legend(fontsize=8, loc="lower right")
        fig.tight_layout()
        fig.savefig(path, dpi=160)
        plt.close(fig)


def outputs(out, raw, exit_dir):
    out.mkdir(exist_ok=True, parents=True)
    all_pop, all_park, all_stock, curve_rows = [], [], [], []
    lines = [
        "# 조용필 11월 28·29일 공연 사전 예측 검증",
        "",
        "두 회차 모두 공식 예정 종료를 관측 기준으로 고정했다. 인구는 올림픽공원 전체의 순감소를, 출차는 공원 전체 차량의 실제 출차를 평가한다. 모든 시각은 한국 시각이다.",
        "",
    ]
    for show in SHOWS:
        d = analyze(show, raw, exit_dir)
        all_pop.extend(d["population"])
        all_park.extend(d["parking"])
        all_stock.extend({"회차": show, **row} for row in d["proxy"])
        origin, obs = d["origin"], d["obs"]
        lines += [f"## {origin:%m월 %d일} · 공식 예정 종료 {origin:%H:%M}", ""]
        if d["points"]:
            points = d["points"]
            expected = 1 + (points[-1][0] - points[0][0]) // FIVE
            lines += [
                f"인구 기준시각 {points[0][0]:%m/%d %H:%M}~{points[-1][0]:%m/%d %H:%M}, 고유 {len(points)}/{expected}개. "
                f"공식 예정 종료 기준 −5~+95분 채점 구간은 {21 - len(d['missing'])}/21개. "
                f"두 수집기에 공통으로 있는 {d['shared']}개 중 최종 최소·최대 인구 또는 대체 여부가 다른 시각은 {d['differences']}개였다.",
                "",
            ]
        if obs:
            lines += [
                f"종료 기준 인구 {obs['base']:,.0f}명, 종료 60~90분 뒤 기준 인구 {obs['floor']:,.0f}명, 순감소 {obs['drop']:,.0f}명. "
                "아래 시각은 5분 관측 사이를 선형 보간해 얻은 추정이다.",
                "",
            ]
            graph(out / f"{show}_공원인구.png", show, d)
            for m, frac, mid in obs["curve"]:
                curve_rows.append(
                    {
                        "회차": show,
                        "기준시각_KST": clock(origin + timedelta(minutes=m)),
                        "경과_분": m,
                        "평활인구": mid,
                        "순감소율_pct": frac * 100,
                    }
                )
        else:
            lines += [
                f"인구 채점 대기. 필요한 기준시각 21개 중 {len(d['missing'])}개가 아직 없다."
                if d["missing"]
                else "인구 순감소 미확인.",
                "",
            ]
        lines += [
            "| 종료 예측 | 조건 | 50% 예측 / 관측 | 차이(분) | 90% 예측 / 관측 | 차이(분) |",
            "|---|---|---|---:|---|---:|",
        ]
        pop = d["population"]
        for i in range(0, len(pop), 2):
            a, b = pop[i : i + 2]
            errs = [
                f"{r['예측빼기관측_분']:+.1f}"
                if r["예측빼기관측_분"] is not None
                else "—"
                for r in (a, b)
            ]
            lines.append(
                f"| {a['예측종료기준']} | {a['조건']} | {display(a['예측_KST'])} / {display(a['공식기준_관측_KST'])} | {errs[0]} | "
                f"{display(b['예측_KST'])} / {display(b['공식기준_관측_KST'])} | {errs[1]} |"
            )
        p = next(
            r
            for r in d["parking"]
            if r["조건"] == "보정(R1127) · 균등" and r["방식"] == "60분보정"
        )
        lines += [
            "",
            f"공식 일정에 맞춘 보정 균등 모델의 +60분 출차 피크는 {p['예측피크_KST']}이다. "
            f"실제 출차 분별 원표 {p['관측_분']}/180분. 관측 피크 {p['관측피크_KST'] or '미확인'}. 모든 조건의 예측·오차는 출차 비교표에 담았다.",
            "",
        ]
        conflicts = [t for t, value in d["stock"].items() if value is None]
        if conflicts:
            labels = ", ".join(t.strftime("%m/%d %H:%M:%S") for t in sorted(conflicts))
            lines += [f"중복 조회의 주차 잔량이 서로 달라 제외한 시각(KST) {labels}.", ""]
        completed = [r for r in d["proxy"] if r["순감소_대"] is not None]
        if completed:
            high = max(r["순감소_대"] for r in completed)
            peak = [
                f"{r['구간시작_KST'][11:]}~{r['구간끝_KST'][11:]}"
                for r in completed
                if r["순감소_대"] == high
            ]
            lines += [
                f"세 구역 주차 잔량의 마지막 유효 관측은 {max(t for t, v in d['stock'].items() if v is not None):%H:%M:%S}이다. 공식 종료 후 {len(completed)}/36개 구간에서 "
                f"가장 큰 5분 순감소는 {', '.join(peak)}의 {high:.1f}대였다. 두 경계의 잔량은 각 경계를 끼운 실측 간격이 4분 이하일 때만 선형 보간했다. "
                "입차와 출차가 함께 반영된 잔량이므로 출차 피크 채점에서 제외했다.",
                "",
            ]
        if obs:
            lines += [f"![공원 인구 순감소와 사전 예측]({show}_공원인구.png)", ""]
        if show == tail.SHOW and tail.FILE.is_file():
            record = frozen(
                tail.FILE,
                show,
                datetime.fromisoformat(
                    read_json(ROOT / "validation/shows.json")[show]["시작"]
                ),
            )
            if record["기존회차예측_SHA256"] != tail.digest(
                PRED / f"{show}.json"
            ) or record["종료대안_SHA256"] != tail.digest(PRED / f"{show}.end.json"):
                raise ValueError("동결 당시의 비교 대상과 현재 예측 파일이 다릅니다.")
            lines += tail.report(out, record, obs, origin, write_csv)
        if show == tail.SHOW and tour.FILE.is_file():
            start = datetime.fromisoformat(
                read_json(ROOT / "validation/shows.json")[show]["시작"]
            )
            lines += tour.report(
                out, frozen(tour.FILE, show, start), origin, obs, write_csv
            )
        for repo in sorted({s["repo"] for s in d["sources"]}):
            commit = next(s["commit"] for s in d["sources"] if s["repo"] == repo)
            lines += [
                f"[{repo.split('/')[-1]} 수집 버전](https://github.com/{repo}/tree/{commit})",
                "",
            ]
    lines += [
        "## 두 날짜에 적용하는 기준",
        "",
        "- 공식 예정 종료 직전·당시의 최근 인구를 기준으로, 60~90분 뒤 중앙 인구까지의 순감소를 100%로 둔다. 서울시 최소·최대 인구의 중간값에 3점 중앙값을 적용한 뒤 50%·90%를 처음 지나는 시각을 보간한다. 인접 관측을 포함해 −5~+95분의 5분 시각이 모두 있어야 채점한다. 차이는 예측 시각에서 관측 시각을 뺀 분이다.",
        "- 실제 종료는 미확인이다. 28일 18시, 29일 17시 올림픽홀에서도 다이나믹 듀오 공연이 시작한다. 우리금융아트홀의 최현우 공연도 두 날짜의 일정에 있다. 이 영향이 섞인 공원 관측으로 KSPO DOME 관객만의 퇴장 시각을 분리할 수 없다. 29일 사전 출차 곡선은 주변 행사 1개를 가정한 기존 파일로 채점한다. [조용필 공식 일정](https://www.ksponco.or.kr/olympicpark/eventInfo/eventInfoView.es?evtSeq=5159&mid=a20301010300) · [다이나믹 듀오](https://www.ksponco.or.kr/olympicpark/eventInfo/eventInfoView.es?evtSeq=5168&mid=a20301070000) · [최현우](https://www.ksponco.or.kr/olympicpark/eventInfo/eventInfoView.es?evtSeq=5136&mid=a20301010100)",
        "- 29일 19:25는 별도로 고정한 예측 종료 시각이다. 이 조건도 공식 19:10을 기준으로 만든 같은 관측 곡선·출차 피크에 대조한다. 검증 도중 예측을 다시 맞추지 않는다.",
        "- 출차는 공식 예정 종료부터 180분 동안 매분 실제 출차 대수가 모두 수록된 원표를 36개 구간으로 합산한다. 공동 최대의 전체 구간, 첫 피크 시차와 가장 가까운 공동 피크 시차를 저장한다. 관측이 빠지면 오차는 빈칸이다. 확인한 입출차 API의 제공 연도는 2025년이다. [공공데이터포털](https://www.data.go.kr/data/15159093/openapi.do) · [운영사 실시간 주차현황](https://www.ksponco.or.kr/pubData/64?mid=a10106000000)",
        "",
        "## 다시 채점하기",
        "",
        "작업공간 루트에서 수집본을 갱신한 뒤 비교 프로그램을 실행한다. 실제 분별 출차가 있으면 회차 이름의 CSV(예: 1129_조용필.csv)를 한 폴더에 두고 두 번째 명령에 `--exit-dir 해당폴더`를 추가한다. 열은 `시각_KST`, `전체_출차대수`이며 선택적인 `자료범위`가 있으면 ‘수록’만 사용한다.",
        "",
        "```sh",
        "python3 work/fetch_cho_weekend.py 1129_조용필",
        "python3 outputs/claude_handoff/kspo-claude/validation/compare_cho_weekend.py",
        "```",
        "",
        "[인구 비교표](공원인구_50_90_시계시각.csv) · [출차 피크 비교표](출차피크_실측대조.csv) · [세 구역 주차 잔량 순감소](주차잔량_참고.csv)",
        "",
    ]
    write_csv(out / "공원인구_50_90_시계시각.csv", all_pop)
    write_csv(out / "출차피크_실측대조.csv", all_park)
    write_csv(out / "주차잔량_참고.csv", all_stock)
    if curve_rows:
        write_csv(out / "공원인구_관측곡선.csv", curve_rows)
    (out / "검증보고서.md").write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ws = ROOT.parents[2]
    ap.add_argument("--raw", type=Path, default=ws / "work/cho_weekend")
    ap.add_argument(
        "--out", type=Path, default=ws / "outputs/2026-11-28_29_조용필_실측검증"
    )
    ap.add_argument("--exit-dir", type=Path, help="회차별 실제 분별 출차 CSV 폴더")
    args = ap.parse_args()
    outputs(args.out, args.raw, args.exit_dir)
