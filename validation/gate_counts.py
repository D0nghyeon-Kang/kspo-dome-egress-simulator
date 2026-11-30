"""공연장 외부 게이트의 5분 통과량과 같은 범위의 현장 집계를 비교합니다."""
from __future__ import annotations

import csv
import math
from collections import defaultdict
from datetime import datetime
from itertools import accumulate
from pathlib import Path
from statistics import mean


BIN_MINUTES = 5
PREDICTION_KEY = "출구별_5분_통과인원"
TIME_FORMAT = "%Y-%m-%d %H:%M"


def door_gates(network) -> dict[str, str]:
    """links.csv에서 바깥 문짝(E-*)과 게이트 홀(G-*)의 연결을 읽습니다."""
    gates = {}
    for link in network.links:
        for hall, door in ((link.a, link.b), (link.b, link.a)):
            if hall.startswith("G-") and door.startswith("E-"):
                gates[door] = hall[2:] + "문"
    return gates


def five_minute_counts(result, dt: float, gates: dict[str, str]) -> dict[str, list[float]]:
    # 웹과 같은 구간 (0,5], (5,10], … 에 문을 통과한 수. 마지막 부분 구간도 포함합니다.
    seconds = BIN_MINUTES * 60
    length = math.ceil(result.finish_s / seconds)
    bins = {name: [0.0] * length for name in sorted(set(gates.values()))}
    for door, series in result.door_out_by_step.items():
        counts = bins[gates[door]]
        for step, people in series.items():
            index = math.ceil((step + 1) * dt / seconds) - 1
            counts[index] += people
    return {name: [round(value, 6) for value in counts] for name, counts in bins.items()}


def venue_summary(condition: dict) -> dict | None:
    """Report audience milestones in the original five-minute door bins of a saved run."""
    gates = condition.get(PREDICTION_KEY)
    audience = condition.get("관객_수")
    if not gates or not audience:
        return None
    if len({len(series) for series in gates.values()}) != 1:
        raise ValueError("출구별 예측 구간 수가 다릅니다.")
    bins = [sum(counts) for counts in zip(*gates.values())]
    if not bins or not math.isclose(sum(bins), audience, abs_tol=0.01):
        raise ValueError("문 통과 인원의 합계와 공연 관객 수가 다릅니다.")
    cumulative = list(accumulate(bins))

    def interval(i):
        return [i * BIN_MINUTES, (i + 1) * BIN_MINUTES]

    def reached(fraction):
        return interval(next(i for i, n in enumerate(cumulative) if n + 1e-5 >= audience * fraction))

    peak = max(bins)
    return {
        "5분별_문통과_명": bins,
        "50%_구간_분": reached(0.5), "90%_구간_분": reached(0.9),
        "최대5분_명": round(peak),
        "최대5분_구간_분": [interval(i) for i, n in enumerate(bins) if math.isclose(n, peak, abs_tol=1e-5)],
    }


def read_observations(path: Path, gates: set[str], end: datetime | None, show: str):
    """반환 키는 (게이트, 종료 후 구간 시작 분). 빈 관측은 제외하고 명시한 0은 유지합니다."""
    observed = {}
    seen = set()
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        headers = reader.fieldnames or []
        time_columns = {"구간시작_분", "구간시작_KST"}.intersection(headers)
        if not {"출구", "실측_인원"}.issubset(headers) or len(time_columns) != 1 or len(headers) != len(set(headers)):
            raise ValueError("현장 CSV에는 출구, 실측_인원, 그리고 구간시작_분 또는 구간시작_KST 중 한 열이 필요합니다.")
        time_column = time_columns.pop()
        if time_column == "구간시작_KST" and end is None:
            raise ValueError("시계 시각으로 집계한 CSV에는 실제 종료 시각이 필요합니다. --end 'YYYY-MM-DD HH:MM'을 지정하세요.")
        for row in reader:
            location = f"현장 CSV {reader.line_num}행"
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"{location}: 열 수가 머리글과 다릅니다.")
            if "공연" in row and row["공연"].strip() != show:
                raise ValueError(f"{location}: 공연 라벨이 {show}와 다릅니다.")
            gate = row["출구"].strip()
            if gate not in gates:
                raise ValueError(f"{location}: 알 수 없는 출구 {gate!r}. 사용 가능한 출구: {', '.join(sorted(gates))}")
            try:
                if time_column == "구간시작_KST":
                    stamp = datetime.strptime(row[time_column].strip(), TIME_FORMAT)
                    minute = int((stamp - end).total_seconds() // 60)
                else:
                    minute = int(row[time_column])
            except ValueError as err:
                raise ValueError(f"{location}: {time_column} 형식을 확인하세요.") from err
            if minute < 0 or minute % BIN_MINUTES:
                raise ValueError(f"{location}: 구간은 공연 종료 기준 0, 5, 10, … 분에 시작해야 합니다.")
            key = (gate, minute)
            if key in seen:
                raise ValueError(f"{location}: {gate}의 {minute}분 구간이 중복됐습니다.")
            seen.add(key)
            value = row["실측_인원"].strip()
            if value:
                if not value.isdecimal():
                    raise ValueError(f"{location}: 실측_인원은 0 이상의 정수 또는 빈칸이어야 합니다.")
                observed[key] = int(value)
    if not observed:
        raise ValueError("현장 CSV에 비교할 인원이 한 건도 없습니다.")
    return observed


def compare(prediction: dict, show: str, field_csv: Path, end: datetime | None, show_start: str | None):
    conditions = prediction["조건"]
    if not conditions or any(PREDICTION_KEY not in c for c in conditions):
        raise ValueError(f"이 예측에는 출구별 5분 기록이 없습니다. 회차 예측은 {show} --predict {prediction['공연']}로 별도 저장하세요. 공연 후 생성한 예측은 사후 계산입니다.")
    gates = set(conditions[0][PREDICTION_KEY])
    if any(set(c[PREDICTION_KEY]) != gates for c in conditions):
        raise ValueError("예측 조건별 출구 목록이 일치하지 않습니다.")
    observed = read_observations(field_csv, gates, end, show)
    timing = "공연 시작 시각 미상"
    if show_start:
        timing = "공연 전" if prediction["고정_시각"] < show_start else "공연 시작 이후"
    details, summaries = [], []
    for condition in conditions:
        common = {"공연": show, "예측_고정_시각": prediction["고정_시각"], "예측_저장_구분": timing, "조건": condition["이름"]}
        errors = defaultdict(list)
        for (gate, start), actual in sorted(observed.items()):
            series = condition[PREDICTION_KEY][gate]
            index = start // BIN_MINUTES
            # 저장된 마지막 구간 이후에는 시뮬레이션상 전원이 문을 통과했습니다.
            expected = series[index] if index < len(series) else 0.0
            error = expected - actual
            details.append({**common, "출구": gate, "구간시작_분": start, "구간끝_분": start + BIN_MINUTES,
                            "실측_인원": actual, "예측_인원": expected, "예측빼기실측_명": round(error, 6)})
            errors[gate].append(error)
        for gate, values in errors.items():
            summaries.append({**common, "출구": gate, "관측_구간_수": len(values),
                              "평균절대오차_명": round(mean(abs(v) for v in values), 3),
                              "평균오차_예측빼기실측_명": round(mean(values), 3)})
    return details, summaries


def write_comparison(out: Path, details: list[dict], summaries: list[dict]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for name, rows in (("gate_compare.csv", details), ("gate_summary.csv", summaries)):
        with (out / name).open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
