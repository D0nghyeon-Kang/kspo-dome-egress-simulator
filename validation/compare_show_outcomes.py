"""공원 인구·출차·승차 관측 대조와 출구 예측 범위. 원자료 작업공간은 --workspace로 지정합니다."""

from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from html import escape
from statistics import median
from pathlib import Path

if __package__:
    from . import run_show as rs, parking_forecast as pf
else:
    import run_show as rs
    import parking_forecast as pf

ROOT = rs.ROOT
DATA = ROOT / "data"
FMT = "%Y-%m-%d %H:%M"


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_csv(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def at(end, minute):
    return (end + timedelta(minutes=minute)).strftime("%H:%M:%S")


def population(workspace, roy):
    external = workspace / "work/cho_1127_eval"
    sessions = read_json(rs.SHOWS)
    cho_info = read_json(external / "shows.json")["1127_조용필"]
    # 11/27 공식 판정은 11/25 저장본(세 조건). 이후 추가한 정체 조건은 원판에 섞지 않습니다.
    cho = read_json(external / "조용필.json")
    rows = []
    for label, info, pred, file, provenance in [
        (
            "1121_로이킴",
            sessions["1121_로이킴"],
            roy,
            rs.POPULATION / "1121_로이킴.csv",
            "보정에 사용한 회차·현재 모델 재계산",
        ),
        (
            "1122_로이킴",
            sessions["1122_로이킴"],
            roy,
            rs.POPULATION / "1122_로이킴.csv",
            "보정에 사용한 회차·현재 모델 재계산",
        ),
        (
            "1127_조용필",
            cho_info,
            cho,
            external / "1127_조용필.csv",
            "11/25 공연 전 고정·다른 가수 검증",
        ),
    ]:
        end = datetime.strptime(info["종료"], FMT)
        obs = rs.cp.observed_curve(
            rs.cp.read_population(file),
            end,
            rs.HORIZON_MIN,
            rs.cp.concurrent_cutoff(info, end),
        )
        curve = [(m, f) for m, f, _ in obs["curve"]]
        anchors = [("확인 종료 기준", end)]
        if label == "1127_조용필":
            scheduled = next(
                r["예정_종료"]
                for r in read_csv(DATA / "raw/kopis_v1/kspo_dome_sessions.csv")
                if r["날짜"] == end.date().isoformat()
            )
            anchors.append(
                (
                    "예정 종료 기준",
                    datetime.combine(
                        end.date(), datetime.strptime(scheduled, "%H:%M").time()
                    ),
                )
            )
        for anchor_name, anchor in anchors:
            for c in pred["조건"]:
                for level in [50, 90]:
                    actual = rs.cp.time_to(curve, level / 100)
                    expected = c[f"{level}%_빠진_분"]
                    diff_seconds = round(
                        (anchor - end).total_seconds() + (expected - actual) * 60
                    )
                    signed = (Decimal(diff_seconds) / 60).quantize(
                        Decimal("0.1"), rounding=ROUND_HALF_UP
                    )
                    rows.append(
                        {
                            "회차": label,
                            "예측버전": provenance,
                            "종료근거": info["확실도"],
                            "예측기준": anchor_name,
                            "기준시각_KST": anchor.strftime("%H:%M"),
                            "시나리오": c["시나리오"],
                            "출발분포": c["출발_분포"],
                            "순감소_백분율": level,
                            "관측_KST": at(end, actual),
                            "예측_KST": at(anchor, expected),
                            "관측_확인종료후_분": rs.cp.egress.round1(actual),
                            "예측_기준후_분": expected,
                            "예측빼기관측_분": float(signed) or 0.0,
                        }
                    )
    return rows


def gate_ranges(roy, workspace):
    key = rs.gate_counts.PREDICTION_KEY
    rows = []
    for label, pred in [
        ("로이킴 11/21·22 동일 배치", roy),
        ("조용필 11/28 사전 고정", read_json(rs.PREDICTIONS / "1128_조용필.json")),
    ]:
        conditions = pred["조건"]
        for gate in sorted(conditions[0][key]):
            series = [c[key][gate] for c in conditions]
            for i in [-1, *range(max(map(len, series)))]:
                values = [
                    sum(arr) if i == -1 else arr[i] if i < len(arr) else 0
                    for arr in series
                ]
                rows.append(
                    {
                        "대상": label,
                        "출구": gate,
                        "구간": "회차 합계" if i == -1 else f"{i * 5}~{(i + 1) * 5}분",
                        "최소_명": round(min(values)),
                        "최대_명": round(max(values)),
                        **{
                            c["이름"].split("(")[0] + "_" + c["출발_분포"]: round(v)
                            for c, v in zip(conditions, values)
                        },
                    }
                )
    # 11/25 저장한 11/27의 세 조건에는 게이트별 총합만 있다. 없는 5분 기록을 재구성하지 않는다.
    original = read_json(workspace / "work/cho_1127_eval/조용필.json")["조건"]
    for gate in original[0]["게이트별_인원"]:
        values = [c["게이트별_인원"][gate] for c in original]
        rows.append(
            {
                "대상": "조용필 11/27 사전 고정",
                "출구": gate,
                "구간": "회차 합계",
                "최소_명": min(values),
                "최대_명": max(values),
                **{
                    c["이름"].split("(")[0] + "_" + c["출발_분포"]: v
                    for c, v in zip(original, values)
                },
            }
        )
    return rows


def parking(workspace):
    lots = defaultdict(dict)
    for r in read_csv(
        workspace / "outputs/validation_02_parking_2025/03_분별_출차문별.csv"
    ):
        if r["자료범위"] == "수록" and r["전체_출차대수"] != "":
            lots[r["공연일"]][datetime.strptime(r["시각_KST"], FMT)] = int(
                r["전체_출차대수"]
            )
    solo = {
        r["날짜"]: int(r["최대관람객수"])
        for r in read_csv(DATA / "processed/kopis/mode_share_days.csv")
        if r["구분"] == "단독"
    }
    suspect = {
        r["날짜"]
        for r in read_csv(DATA / "processed/kopis/start_to_surge.csv")
        if r["제외"]
    }
    jobs, cases = [], []
    for s in read_csv(DATA / "raw/kopis_v1/kspo_dome_sessions.csv"):
        day = s["날짜"]
        if (
            not day.startswith("2025")
            or day not in solo
            or not s["예정_종료"]
            or day in suspect
            or s["회차수"] != "1"
        ):
            continue
        end = datetime.strptime(day + " " + s["예정_종료"], FMT)
        minutes = [lots[day].get(end + timedelta(minutes=m)) for m in range(180)]
        if None in minutes:
            continue
        actual = [sum(minutes[m : m + 5]) for m in range(0, 180, 5)]
        jobs.append({"scenario": "R1120", "people": solo[day]})
        cases.append((day, s["공연명"], end, actual))
    cho_day = "2026-11-27"
    cho_inputs = read_json(workspace / "work/cho_1127_eval/조용필.json")["조건"]
    jobs.append({"scenario": "R1127", "people": cho_inputs[1]["관객_수"]})
    cases.append((cho_day, "조용필", datetime.strptime(cho_day + " 21:25", FMT), None))
    rows = []
    for job, (day, title, end, actual), pair in zip(jobs, cases, pf.replay(jobs)):
        observed = pf.observed_ranges(actual or [])
        row = {"날짜": day, "공연": title, "시나리오": job["scenario"], "관객수_입력": job["people"],
               "종료기준": "예정" if actual else "관람객 확인", "종료_KST": end.strftime("%H:%M"),
               "관측상태": "실제 출차" if actual else "출차 원표 미확인·주차 잔량만 보유",
               "관측_5분피크시작_KST": " / ".join(pf.clock(end, m) for m in pf.starts(observed)),
               "관측_피크구간_KST": pf.bands(end, observed), "관측_피크_대": max(actual) if actual else None}
        for method in pf.METHODS:
            prefix = "" if method == "기존" else method + "_"
            spans = pair[method]["피크_구간_분"]
            first, nearest = pf.differences(spans, observed)
            row.update({
                prefix + "예측_5분피크시작_KST": " / ".join(pf.clock(end, m) for m in pf.starts(spans)),
                prefix + "예측_피크구간_KST": pf.bands(end, spans),
                prefix + "예측_피크_대": round(pair[method]["피크_대"], 2),
                prefix + "첫피크_예측빼기관측_분": first, prefix + "동률포함_최소시차_분": nearest,
                prefix + "동률포함_구간일치": nearest == 0 if nearest is not None else None})
        rows.append(row)
    return rows


def transit(workspace):
    base = workspace / "outputs"
    rows = []

    def add(day, target, obs, pred, weekday, source):
        observed = int(obs) if obs != "" else None
        rows.append(
            {
                "날짜": day,
                "대상": target,
                "시각단위": "1시간·구간 시작(KST)",
                "평가": source,
                "보정예측_시": int(pred),
                "같은요일_예측_시": int(weekday),
                "관측_시": observed,
                "예측빼기관측_시간": int(pred) - observed
                if observed is not None
                else None,
            }
        )

    for r in read_csv(base / "2025_5호선_버스_퇴장검증/공연일별_저녁합계_피크.csv"):
        if r["대상"] in {"올림픽공원역 5호선", "주변 버스 합계"}:
            add(
                r["날짜"],
                r["대상"],
                r["관측정점_시"],
                r["과거출차보정_피크_시"],
                r["같은요일평균_피크_시"],
                "2025년 4분기 미학습 공연",
            )
    for r in read_csv(base / "9호선_퇴장시각_보정/공연일별_예측.csv"):
        add(
            r["날짜"],
            "올림픽공원역 9호선",
            r["관측승차정점_시"],
            r["과거출차보정_승차정점_시"],
            r["같은요일평균_승차정점_시"],
            "2025년 4분기 미학습 공연",
        )
    cho = read_csv(base / "2026-11-27_조용필_외부검증/교통_저녁합계_피크_검증.csv")
    weekday = {r["대상"]: r["예측피크_시"] for r in cho if r["방법"] == "같은요일평균"}
    for r in cho:
        if r["방법"] == "과거출차보정":
            add(
                "2026-11-27",
                r["대상"],
                r["실제피크_시"],
                r["예측피크_시"],
                weekday[r["대상"]],
                "공연 전 가용 입력으로 사후 재현",
            )
    return rows


def table(headers, rows):
    head = "".join(f"<th scope='col'>{escape(str(v))}</th>" for v in headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{escape(str(v))}</td>" for v in row) + "</tr>"
        for row in rows
    )
    return f"<div class='scroll'><table class='tbl'><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>"


def people(row):
    lo, hi = row["최소_명"], row["최대_명"]
    return f"{lo:,}" if lo == hi else f"{lo:,}~{hi:,}"


def frozen_parking_table():
    rows = []
    for label in read_json(rs.SHOWS):
        if label.startswith("_"):
            continue
        for suffix in (".parking.json", ".json"):
            path = rs.PREDICTIONS / (label + suffix)
            if not path.is_file():
                continue
            record = read_json(path)
            forecast = record.get("출차_예측")
            if record.get("회차") != label or not forecast or not forecast["예정종료_KST"]:
                continue
            end = datetime.strptime(forecast["예정종료_KST"], FMT)
            artist = record["공연"]
            for condition in forecast["조건"]:
                if condition["시나리오"] == rs.RUNS[artist][1] and condition["출발_분포"] == "uniform":
                    rows.append([label.replace("_", " "), record["고정_시각"], end.strftime("%H:%M"),
                                 *[pf.bands(end, condition[m]["피크_구간_분"]) for m in pf.METHODS]])
            break
    if not rows:
        return ""
    return "<h3>회차별 고정 예측 · 균등 출발 0~38분</h3>" + table(
        ["회차", "예측 저장(KST)", "예정 종료", "기존 피크", "+60분 피크"], rows)


def report(datasets):
    pop, park, ride, gate = [
        datasets[k] for k in ("공원인구", "출차피크", "승차피크", "출구범위")
    ]
    car = [r for r in park if r["관측_피크_대"] is not None]
    primary = [
        r
        for r in pop
        if r["시나리오"].startswith("R")
        and r["출발분포"] == "uniform"
        and r["예측기준"] == "확인 종료 기준"
    ]
    pop_rows = []
    for fifty in (r for r in primary if r["순감소_백분율"] == 50):
        ninety = next(
            r
            for r in primary
            if r["회차"] == fifty["회차"] and r["순감소_백분율"] == 90
        )
        pop_rows.append(
            [
                fifty["회차"].replace("_", " "),
                fifty["기준시각_KST"],
                fifty["관측_KST"],
                fifty["예측_KST"],
                ninety["관측_KST"],
                ninety["예측_KST"],
                f"{ninety['예측빼기관측_분']:+.1f}",
            ]
        )
    targets = ["올림픽공원역 5호선", "올림픽공원역 9호선", "주변 버스 합계"]
    transit_rows = []
    for target in targets:
        matched = [
            r
            for r in ride
            if r["날짜"].startswith("2025")
            and r["대상"] == target
            and r["관측_시"] is not None
        ]
        transit_rows.append(
            [
                target,
                len(matched),
                sum(r["같은요일_예측_시"] == r["관측_시"] for r in matched),
                sum(r["보정예측_시"] == r["관측_시"] for r in matched),
                sum(abs(r["예측빼기관측_시간"]) <= 1 for r in matched),
            ]
        )

    def hour(h):
        return "미확인" if h is None else f"{h:02d}:00~{h + 1:02d}:00"

    target_rows = [
        [r["대상"], hour(r["보정예측_시"]), hour(r["관측_시"])]
        for r in ride
        if r["날짜"] == "2026-11-27"
    ]
    totals = [r for r in gate if r["구간"] == "회차 합계"]
    labels = [
        "로이킴 11/21·22 동일 배치",
        "조용필 11/27 사전 고정",
        "조용필 11/28 사전 고정",
    ]
    totals_by_gate = {(r["대상"], r["출구"]): people(r) for r in totals}
    gate_rows = [
        [g, *[totals_by_gate.get((label, g), "—") for label in labels]]
        for g in sorted({r["출구"] for r in totals})
    ]
    gate_tables = []
    for label in dict.fromkeys(r["대상"] for r in totals):
        by_bin = defaultdict(dict)
        for r in gate:
            if r["대상"] == label and r["구간"] != "회차 합계":
                by_bin[r["구간"]][r["출구"]] = people(r)
        if not by_bin:
            continue
        names = sorted(next(iter(by_bin.values())))
        gate_tables.append(
            "<h3>"
            + escape(label)
            + "</h3>"
            + table(
                ["종료 후", *names],
                [[b, *[by_bin[b][g] for g in names]] for b in by_bin],
            )
        )

    def download(name):
        return f'<a download href="{name}.csv">{name} CSV</a>'

    cho_parking = park[-1]
    holdout = [r for r in car if "2025-07" <= r["날짜"] < "2026"]
    def mae(column):
        return sum(abs(r[column]) for r in holdout) / len(holdout)
    if holdout:
        holdout_text = (f"상반기 회차에서 정한 +60분을 하반기 {len(holdout)}개 공연일에 적용했습니다. "
                        f"첫 피크 평균 절대오차는 기존 {mae('첫피크_예측빼기관측_분'):.1f}분, "
                        f"보정 {mae('60분보정_첫피크_예측빼기관측_분'):.1f}분입니다.")
    else:
        holdout_text = "하반기 비교 자료가 없습니다."
    median_gap = median(r["동률포함_최소시차_분"] for r in car)
    median_first = median(r["첫피크_예측빼기관측_분"] for r in car)
    early = sum(r["첫피크_예측빼기관측_분"] < 0 for r in car)
    return f"""<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>공연 후 이동 예측 검증 | KSPO DOME</title><link rel="stylesheet" href="../../style.css">
<style>main.report{{max-width:1020px;margin:auto;background:white;padding:clamp(16px,4vw,44px);line-height:1.65}}.report h1{{font-size:1.9rem}}.report h2{{margin-top:2rem}}.report .scroll{{overflow-x:auto}}.report table td,.report table th{{white-space:nowrap}}.report summary{{cursor:pointer}}.report details{{margin:12px 0}}.report a{{color:#174b81}}</style>
<main class="report"><a href="../../index.html">시뮬레이터</a><h1>공연 후 이동 예측 검증</h1>
<h2>공원 인구가 줄어든 시각</h2>
<p>기준 모델은 균등 출발 0~38분입니다. 50%와 90%는 종료 직전부터 종료 60~90분 뒤까지 올림픽공원 전체의 추정 인구가 순감소한 양을 기준으로 합니다. 5분 관측 사이를 보간해 표에 초까지 표시했습니다. 차이는 예측에서 관측을 뺀 값입니다.</p>
{
        table(
            [
                "회차",
                "확인 종료",
                "50% 관측",
                "50% 예측",
                "90% 관측",
                "90% 예측",
                "90% 차이(분)",
            ],
            pop_rows,
        )
    }
<p>로이킴 11/21·22는 보정에 사용한 회차입니다. 종료 근거의 불확실성은 각각 ±3분·±10분입니다. 11/20은 공연 중 공원 인구에 다른 요인이 섞여 제외했습니다. 조용필 11/27은 11/25 고정 예측을 사용했고, 종료 21:25(±5분) 기준으로 계산했습니다. 23:10에 끝난 동시 공연 이전 관측만 사용했습니다. 사전에 알 수 있었던 예정 종료 21:10을 쓰면 90% 예측은 21:50:42로 관측보다 약 32분 이릅니다. 11/28은 공연 전 저장한 출구·출차 예측을 수록했습니다.</p>
{download("공원인구")}
<h2>주차장 출차 피크</h2>
<p>2025년 단독·하루 1회 대형 공연 중 공지 종료가 있고 그 뒤 3시간의 출차 원표가 온전한 날을 골랐습니다. 기존 자료가 회차 시각 오류로 분류한 날을 제외했습니다. 실제는 공원 전체 출차이고 예측은 공연 관객 차량입니다. 공연별 좌석 배치가 없어 로이킴 보정 배치(R1120)에 각 날의 최대 관람객 수를 넣고 웹의 주차장 이동·대기 계산을 다시 실행했습니다. 주차 비율·처리량 산정에 2025년 자료를 사용했으므로 이 비교는 과거 재현입니다.</p>
<p>{len(car)}일 중 {
        early
    }일에서 예측의 첫 피크가 관측보다 일렀습니다. 5분 합계가 공동 최대면 모든 구간을 보존했습니다. 첫 구간끼리의 시차 중앙값은 {
        median_first:+g}분, 동률 중 가장 가까운 구간끼리의 절대시차 중앙값은 {
        median_gap:g}분입니다. 예정 종료와 실제 종료의 차이도 이 오차에 들어갑니다.</p>
<p>{holdout_text} 보정은 출차 곡선 전체를 60분 늦추며 총 대수와 5분당 최대 대수는 유지합니다. 이 비교는 전체 자료의 경향을 확인한 뒤 수행한 탐색 결과입니다.</p>
<details><summary>2025년 회차별 출차 피크 보기</summary><p>시각은 KST이며 끝 시각은 다음 구간의 시작입니다. 떨어진 공동 피크는 따로 표시합니다.</p>{
        table(
            ["날짜", "공연", "기존 피크", "+60분 피크", "관측 피크", "기존 최소시차(분)", "보정 최소시차(분)"],
            [[r["날짜"], r["공연"], r["예측_피크구간_KST"], r["60분보정_예측_피크구간_KST"], r["관측_피크구간_KST"],
              r["동률포함_최소시차_분"], r["60분보정_동률포함_최소시차_분"]] for r in car],
        )
    }</details>
<p>11/27 조용필의 확인 종료 기준 피크는 기존 {cho_parking["예측_피크구간_KST"]}, +60분 보정 {cho_parking["60분보정_예측_피크구간_KST"]}입니다. 그날 수집한 주차장 잔량은 입차와 출차가 함께 반영돼 실제 출차 피크는 미확인입니다.</p>{
        download("출차피크")
    }
{frozen_parking_table()}
<h2>대중교통 승차 피크</h2><p>2025년 1~9월 학습 뒤 4분기 미학습 공연에서 18~24시 중 승차가 가장 많은 1시간을 비교했습니다. 역·정류장 도착량을 계산하는 웹 모형과 별도로, 기존 작업공간의 승차 예측 모델(과거 출차시각 보정)을 사용했습니다. 버스는 공연장 주변 15곳 합계입니다. 동률은 이른 시간으로 비교했습니다.</p>
{
        table(
            ["대상", "관측일", "요일평균 적중", "보정 적중", "보정 ±1시간 이내"],
            transit_rows,
        )
    }
<h3>조용필 11/27</h3><p>2025년 교통 모델을 당시 알 수 있었던 일정으로 사후 재현한 결과입니다. 미확인 값은 점수에서 제외했습니다.</p>{
        table(["대상", "예측 피크", "관측 피크"], target_rows)
    }{download("승차피크")}
<h2>출구별 시나리오 예측 범위</h2><p>각 조건에서 계산한 최솟값~최댓값(명)입니다. 로이킴과 조용필 11/28은 기본 균등·보정 균등·보정 중간집중·정체의 네 조건입니다. 11/27 공연 전 원본에는 정체를 제외한 세 조건의 회차 총합만 있고 1층 문은 합계로 저장됐습니다. 개별 수치가 없는 칸은 —로 표시했습니다. 1층 문 0명은 닫힌 것으로 둔 모델 설정입니다. 출구 실측은 확보 전이며, 각 출구의 최댓값은 서로 다른 시나리오에서 나올 수 있습니다.</p>
{table(["출구", "로이킴 11/21·22 (회차당)", "조용필 11/27", "조용필 11/28"], gate_rows)}
<details><summary>출구별 5분 단위 예측 범위 보기</summary>{
        "".join(gate_tables)
    }</details>{download("출구범위")}</main></html>
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--workspace",
        type=Path,
        default=ROOT.parents[2],
        help="outputs와 work/cho_1127_eval이 있는 기존 작업공간",
    )
    ap.add_argument("--out", type=Path, default=ROOT / "web/data/outcomes")
    args = ap.parse_args()
    roy = rs.predict("로이킴")
    datasets = {
        "공원인구": population(args.workspace, roy),
        "출차피크": parking(args.workspace),
        "승차피크": transit(args.workspace),
        "출구범위": gate_ranges(roy, args.workspace),
    }
    args.out.mkdir(exist_ok=True, parents=True)
    for name, rows in datasets.items():
        write_csv(args.out / (name + ".csv"), rows)
    (args.out / "검증결과.html").write_text(report(datasets), encoding="utf-8")


if __name__ == "__main__":
    main()
