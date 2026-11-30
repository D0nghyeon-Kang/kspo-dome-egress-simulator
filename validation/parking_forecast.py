"""공연 종료 후 출차 예측 두 개를 같은 기준시각·관측 창으로 대조합니다."""
import csv
import json
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

FMT = "%Y-%m-%d %H:%M"
METHODS = ("기존", "60분보정")
BIN = 5
WINDOW = 180


def replay(jobs):
    output = subprocess.run(
        ["node", str(Path(__file__).with_name("parking_peak_replay.mjs")), "--both"],
        input=json.dumps(jobs), text=True, capture_output=True,
    )
    if output.returncode:
        raise ValueError(f"출차 모형 실행 실패: {output.stderr.strip()}")
    return json.loads(output.stdout)


def scheduled_end(sessions, start_text, artist):
    if not start_text or not sessions.is_file():
        return None
    start = datetime.strptime(start_text, FMT)
    with sessions.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            if (row["날짜"] == start.strftime("%Y-%m-%d") and artist in row["공연명"]
                    and row["마지막_시작"] == start.strftime("%H:%M") and row["예정_종료"]):
                end = datetime.strptime(row["날짜"] + " " + row["예정_종료"], FMT)
                return end + timedelta(days=int(end < start))
    return None


def freeze(conditions, end):
    jobs = [{"scenario": scenario, "profile": profile} for _, scenario, profile in conditions]
    return {"예정종료_KST": end.strftime(FMT) if end else None, "집계_분": BIN,
            "조건": [{"이름": name, "시나리오": scenario, "출발_분포": profile, **pair}
                   for (name, scenario, profile), pair in zip(conditions, replay(jobs))]}


def observed_ranges(series):
    peak = max(series, default=0)
    ranges = []
    for i, value in enumerate(series):
        if peak <= 0 or value != peak:
            continue
        if ranges and ranges[-1][1] == i * BIN:
            ranges[-1][1] += BIN
        else:
            ranges.append([i * BIN, (i + 1) * BIN])
    return ranges


def starts(ranges):
    return [m for left, right in ranges for m in range(left, right, BIN)]


def clock(end, m):
    stamp = end + timedelta(minutes=m)
    days = (stamp.date() - end.date()).days
    suffix = f"(+{days}일)" if days else ""
    return stamp.strftime("%H:%M") + suffix


def bands(end, ranges):
    return " / ".join(f"{clock(end, left)}~{clock(end, right)}" for left, right in ranges)


def differences(predicted, observed):
    p, o = starts(predicted), starts(observed)
    if not p or not o:
        return None, None
    return p[0] - o[0], min(abs(a - b) for a in p for b in o)


def observed_window(source, end):
    minutes = {}
    with source.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if not {"시각_KST", "전체_출차대수"} <= set(reader.fieldnames or []):
            raise ValueError("분별 출차 CSV에 시각_KST, 전체_출차대수 열이 필요합니다.")
        for row in reader:
            stamp = datetime.strptime(row["시각_KST"], FMT)
            if not end <= stamp < end + timedelta(minutes=WINDOW):
                continue
            if row.get("자료범위", "수록") != "수록" or not row["전체_출차대수"].strip():
                continue
            value = int(row["전체_출차대수"])
            if value < 0 or stamp in minutes:
                raise ValueError(f"{stamp:{FMT}} 출차 대수가 음수이거나 시각이 중복됐습니다.")
            minutes[stamp] = value
    actual = []
    if len(minutes) == WINDOW:
        values = [minutes[end + timedelta(minutes=i)] for i in range(WINDOW)]
        actual = [sum(values[i:i+BIN]) for i in range(0, WINDOW, BIN)]
    return actual, len(minutes)


def compare(snapshot, source, end):
    actual, covered = observed_window(source, end)
    observed = observed_ranges(actual)
    if not actual:
        status = "미확인"
    else:
        status = "수록" if observed else "출차 0대"
    rows = []
    methods = [
        (condition["이름"], method, condition[method])
        for condition in snapshot["조건"]
        for method in METHODS
    ]
    if "기본모델" in snapshot:
        forecast = snapshot["기본모델"]
        curve = forecast["5분출차_대"]
        methods.insert(
            0,
            (
                "공원 전체",
                forecast["방법"],
                {"피크_구간_분": observed_ranges(curve), "피크_대": max(curve)},
            ),
        )
    for name, method, version in methods:
        spans = version["피크_구간_분"]
        first, nearest = differences(spans, observed)
        rows.append(
            {
                "조건": name,
                "예측방식": method,
                "종료기준_KST": end.strftime(FMT),
                "관측_분": covered,
                "관측상태": status,
                "예측_피크_KST": bands(end, spans),
                "관측_피크_KST": bands(end, observed),
                "예측_피크_대": round(version["피크_대"], 2),
                "관측_피크_대": max(actual, default=None),
                "첫피크_예측빼기관측_분": first,
                "동률포함_최소시차_분": nearest,
            }
        )
    return rows
