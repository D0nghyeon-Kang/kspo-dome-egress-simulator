"""예측 시점에 확인된 동일 투어 회차를 이용한 공연 종료 시각 대안."""

import csv
from datetime import datetime, timedelta
from statistics import median

FMT = "%Y-%m-%d %H:%M"


def records(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def estimate(tour, start, planned, cutoff, history):
    cutoff = min(start, cutoff)
    earlier = [
        r
        for r in history
        if r["투어ID"] == tour
        and (
            datetime.fromisoformat(r["공식시작_KST"])
            < datetime.fromisoformat(r["확인종료_KST"])
            <= datetime.fromisoformat(r["사용가능_KST"])
            <= cutoff
        )
    ]
    paired = [r for r in earlier if r["공식예정종료_KST"]]
    if planned and paired:
        reference, root, key = paired, planned, "공식예정종료_KST"
        method = "이전 회차의 공식 예정 대비 지연 중앙값"
    elif earlier:
        reference, root, key = earlier, start, "공식시작_KST"
        method = "이전 회차의 공식 시작부터 확인 종료까지 중앙값"
    else:
        return planned, "공식 예정" if planned else "미확인", []
    offsets = [
        (
            datetime.fromisoformat(r["확인종료_KST"]) - datetime.fromisoformat(r[key])
        ).total_seconds()
        for r in reference
    ]
    return root + timedelta(seconds=median(offsets)), method, reference


def target_session(sessions, start, artist):
    matches = [
        r
        for r in sessions
        if r["날짜"] == start.date().isoformat()
        and r["마지막_시작"] == start.strftime("%H:%M")
        and artist in r["공연명"]
        and r["회차수"] == "1"
        and r["KOPIS_ID"]
    ]
    if len(matches) != 1:
        raise ValueError("KOPIS에서 회차와 투어를 하나로 특정할 수 없습니다.")
    row = matches[0]
    if not row["예정_종료"]:
        return row["KOPIS_ID"], None
    end = datetime.fromisoformat(f"{row['날짜']} {row['예정_종료']}")
    return row["KOPIS_ID"], end + timedelta(days=int(end < start))


def alternative(snapshot, parking, start, cutoff, sessions, history):
    if cutoff >= start:
        raise ValueError("사전 예측 고정은 공식 시작 전에만 가능합니다.")
    tour, planned = target_session(sessions, start, snapshot["공연"])
    end, method, reference = estimate(tour, start, planned, cutoff, history)
    if end is None:
        raise ValueError("공식 예정 종료와 사용 가능한 이전 회차가 모두 없습니다.")

    def clock(offset):
        return (end + timedelta(minutes=offset)).isoformat(sep=" ", timespec="seconds")

    conditions = []
    parked = {r["이름"]: r for r in parking["조건"]}
    for c in snapshot["조건"]:
        spans = parked[c["이름"]]["60분보정"]["피크_구간_분"]
        conditions.append(
            {
                "조건": c["이름"],
                "공원50%_KST": clock(c["50%_빠진_분"]),
                "공원90%_KST": clock(c["90%_빠진_분"]),
                "출차공동피크_KST": [
                    [clock(left), clock(right)] for left, right in spans
                ],
            }
        )
    return {
        "고정_시각": cutoff.strftime(FMT),
        "회차": snapshot["회차"],
        "투어ID": tour,
        "기존예측_고정시각": snapshot["고정_시각"],
        "공식예정종료_KST": planned.strftime(FMT) if planned else None,
        "보정예측종료_KST": end.isoformat(sep=" ", timespec="seconds"),
        "방법": method,
        "참조한_확인종료": reference,
        "조건": conditions,
    }
