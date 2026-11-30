"""2025년 KSPO DOME 공연 달력과 차량 5분 집계. 월별 CSV와 API는 합산하지 않는다."""

import csv
import json
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
YEAR = date(2025, 1, 1)
DAY = 288
SIZE = DAY * 366
STAMP = "%Y-%m-%d %H:%M"
NAMES = {"monthly": "문화빅데이터 월별", "api": "API 008"}


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def write_csv(path, rows):
    rows = iter(rows)
    first = next(rows)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(first))
        w.writeheader()
        w.writerow(first)
        w.writerows(rows)


def day_slot(day):
    return (day - YEAR).days * DAY


def slot(stamp):
    return day_slot(stamp.date()) + stamp.hour * 12 + stamp.minute // 5


def count_times(series):
    times = pd.to_datetime(series, format="%Y-%m-%d %H:%M:%S", errors="raise")
    if times.isna().any():
        raise ValueError("차량 시각 누락")
    idx = (times - pd.Timestamp(YEAR)) // pd.Timedelta(minutes=5)
    return np.bincount(idx[(idx >= 0) & (idx < SIZE)], minlength=SIZE)


def load_traffic(workspace, monthly_dir):
    work = workspace / "work"
    audit = json.loads((work / "parking_2025_source_comparison.json").read_text())
    copies = json.loads((work / "monthly_download_duplicates.json").read_text())
    owners = defaultdict(list)
    for file_id, months in audit["monthly_partitions"].items():
        for month in months:
            if month.startswith("2025-"):
                owners[month].append(file_id)
    partitions = defaultdict(set)
    for month, files in owners.items():
        if len(files) == 1:
            owner = files[0]
        else:
            check = copies[month.replace("-", "")]
            if (
                set(files) != {check["preferred"], check["duplicate"]}
                or check["only_preferred"]
                or check["only_duplicate"]
            ):
                raise ValueError(f"중복 파티션 검증 실패 {month}")
            owner = check["preferred"]
        partitions[owner].add(month)

    traffic = {s: np.zeros((2, SIZE), dtype=np.int64) for s in NAMES}
    for file_id, months in partitions.items():
        path = monthly_dir / f"KS_OLPARK_VHCLE_USE_STTUS_{file_id}.csv"
        for chunk in pd.read_csv(
            path, usecols=["DAY_ORD_VALUE", "ENTVHCL_DT", "LVVHCL_DT"], chunksize=200000
        ):
            kept = chunk[chunk.DAY_ORD_VALUE.str[:7].isin(months)]
            if not (kept.DAY_ORD_VALUE == kept.ENTVHCL_DT.str[:10]).all():
                raise ValueError(f"입차 기준일 불일치 {path.name}")
            for i, col in enumerate(["ENTVHCL_DT", "LVVHCL_DT"]):
                traffic["monthly"][i] += count_times(kept[col])
    api = workspace / "outputs/올림픽공원_2025_전체구역_입출차.csv.gz"
    for chunk in pd.read_csv(api, usecols=["입차일시", "출차일시"], chunksize=200000):
        for i, col in enumerate(["입차일시", "출차일시"]):
            traffic["api"][i] += count_times(chunk[col])

    # 독립적으로 감사한 일별 원표와 출차 분별 집계를 대조한다. 동일 시각에 여러 차량이 있을 수 있다.
    with np.load(work / "parking_2025_source_comparison.npz") as ref:
        for src, counts in traffic.items():
            for i, field in enumerate(["arrivals", "departures"]):
                raw = audit[src][field]
                daily = [
                    raw.get((YEAR + timedelta(days=d)).isoformat(), 0)
                    for d in range(366)
                ]
                np.testing.assert_array_equal(
                    counts[i].reshape(-1, DAY).sum(axis=1), daily
                )
            np.testing.assert_array_equal(
                counts[1], ref[src].sum(axis=1).reshape(-1, 5).sum(axis=1)
            )
    return traffic


@dataclass
class CalendarDay:
    day: date
    title: str
    tour: str
    first_start: str
    last_start: str
    end: str
    nearby: int
    audience: int
    reason: str
    sources: str


def calendar(workspace):
    sessions = {
        r["날짜"]: r
        for r in read_csv(ROOT / "data/raw/kopis_v1/kspo_dome_sessions.csv")
        if r["날짜"].startswith("2025-")
    }
    large = {
        r["날짜"]: r
        for r in read_csv(ROOT / "data/processed/kopis/mode_share_days.csv")
    }
    dome, nearby, park_dates = defaultdict(list), defaultdict(set), set()
    for row in read_csv(workspace / "outputs/2025_오륜동_공연예측/공원_공연일정.csv"):
        d = row["날짜"]
        park_dates.add(date.fromisoformat(d))
        if "KSPO DOME" in row["장소"]:
            dome[d].append(row)
        elif row["전날까지등록"] == "1":
            nearby[d].add(row["행사ID"])
    days = []
    for key in sorted(sessions.keys() | dome.keys()):
        day = date.fromisoformat(key)
        s, other, big = sessions.get(key, {}), dome.get(key, []), large.get(key, {})
        names = " / ".join(dict.fromkeys(r["공연명"] for r in other))
        times = sorted(
            {
                t
                for r in other
                for t in r["KSPO_시작시각"].split("|")
                if re.fullmatch(r"\d\d:\d\d", t)
            }
        )
        last = s.get("마지막_시작", "")
        end = s.get("예정_종료", "")
        reason = ""
        if big.get("구분") != "단독":
            reason = "팀 대형 단독공연 분류 외"
        elif not last or not end:
            reason = "KOPIS 회차 시각 미확인"
        elif s.get("회차수") != "1" or len(times) > 1:
            reason = "하루 여러 회차"
        elif not times or times != [last]:
            reason = "공지와 KOPIS 시작 불일치·미확인"
        first = times[0] if times else (last if s.get("회차수") == "1" else "")
        days.append(
            CalendarDay(
                day,
                s.get("공연명") or names,
                s.get("KOPIS_ID", ""),
                first,
                last or (times[-1] if times else ""),
                end,
                len(nearby[key]),
                int(big.get("최대관람객수") or 0),
                reason,
                " + ".join(
                    name
                    for name, found in [("KOPIS", s), ("공원 공지", other)]
                    if found
                ),
            )
        )
    return days, park_dates | {x.day for x in days}


class Parking:
    def __init__(self, traffic):
        self.traffic = traffic
        self.daily = {
            s: counts.reshape(2, -1, DAY).sum(axis=2) for s, counts in traffic.items()
        }

    def source(self, day):
        n = (day - YEAR).days
        for s in NAMES:
            if self.daily[s][0, n]:
                return s
        return max(NAMES, key=lambda s: self.daily[s][1, n])

    def status(self, src, n):
        if not (0 <= n < 365) or not self.daily[src][0, n]:
            return "부분" if 0 <= n < 366 and self.daily[src][1, n] else "미확인"
        if src == "api" and YEAR + timedelta(days=n) == date(2025, 8, 2):
            return "부분"
        return "수록"

    def window(self, src, start, bins, direction):
        pos = slot(start)
        if start.minute % 5 or not 0 <= pos <= SIZE - bins:
            return None
        if any(
            self.status(src, n) != "수록"
            for n in range(pos // DAY, (pos + bins - 1) // DAY + 1)
        ):
            return None
        return self.traffic[src][direction, pos : pos + bins]

    def table(self, days, catalog):
        for event, info in zip(days, catalog):
            src = self.source(event.day)
            start = datetime.combine(event.day, datetime.min.time())
            pos = day_slot(event.day)
            status = self.status(src, pos // DAY)
            refs = [
                day_slot(date.fromisoformat(d))
                for d in info["평시참조일"].split("|")
                if d
            ]
            normal = (
                np.mean([self.traffic[src][:, j : j + DAY] for j in refs], axis=0)
                if refs
                else None
            )
            for i in range(DAY):
                a, b = self.traffic[src][:, pos + i]
                yield {
                    "공연일": event.day,
                    "공연명": event.title,
                    "KOPIS_ID": event.tour,
                    "5분시작_KST": (start + timedelta(minutes=i * 5)).strftime(STAMP),
                    "집계원본": NAMES[src] if status != "미확인" else "",
                    "자료범위": status,
                    "입차_대": int(a) if a or status == "수록" else "",
                    "출차_대": int(b) if b or status == "수록" else "",
                    "평시_입차_대": round(normal[0, i], 3) if refs else "",
                    "평시_출차_대": round(normal[1, i], 3) if refs else "",
                    "평시대비_입차차이_대": round(a - normal[0, i], 3) if refs else "",
                    "평시대비_출차차이_대": round(b - normal[1, i], 3) if refs else "",
                }


def at(day, hhmm):
    return datetime.fromisoformat(f"{day} {hhmm}")
