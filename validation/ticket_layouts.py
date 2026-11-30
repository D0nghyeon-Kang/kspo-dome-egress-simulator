"""Pre-concert ticket-map features. Section identifiers use architectural floors."""

import csv
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

CATALOG = Path(__file__).resolve().parents[1] / "data/raw/ticket_layouts/판매구역.csv"
SCHEDULE = CATALOG.with_name("스탠딩_예매일정.csv")


def standing_schedule(path=SCHEDULE):
    """Keep the ticket office's planned finish separate from live-broadcast slots."""
    sessions = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for r in csv.DictReader(stream):
            day = date.fromisoformat(r["공연일"])
            start = datetime.fromisoformat(f"{day} {r['예매시작_KST']}")
            if day in sessions or not all(r[k] for k in ("행사ID", "시작공지", "소요시간확인페이지")):
                raise ValueError(f"예매 일정 확인 필요 {day}")
            for duration, end in (("현장공지_러닝타임_분", "현장예정종료_KST"),
                                  ("생중계편성_분", "생중계예정종료_KST")):
                mins = r[duration]
                if bool(mins) != bool(r[end]) or (mins and (
                    int(mins) <= 0 or start + timedelta(minutes=int(mins)) != datetime.fromisoformat(r[end])
                )):
                    raise ValueError(f"시작·소요·종료 불일치 {day} {end}")
            if r["생중계편성_분"] and not (r["편성출처"] and r["중계회차공지"]):
                raise ValueError(f"중계 편성 근거 누락 {day}")
            sessions[day] = r
    return sessions


def sections(value, low, high):
    out = set()
    for item in value.split("|"):
        part = list(map(int, item.split("-")))
        if len(part) > 2 or not low <= part[0] <= part[-1] <= high:
            raise ValueError(f"구역 범위 오류: {item}")
        new = set(range(part[0], part[-1] + 1))
        if out & new:
            raise ValueError(f"중복 구역: {item}")
        out.update(new)
    return frozenset(out)


@dataclass(frozen=True)
class Layout:
    key: str
    published: date
    days: tuple
    mode: str
    blocks: tuple
    lower: frozenset
    upper: frozenset

    def distance(self, other, features="both"):
        if features not in ("mode", "zones", "both"):
            raise ValueError("알 수 없는 좌석 변수")
        diff = float(self.mode != other.mode) if features in ("mode", "both") else 0.0
        if features in ("zones", "both"):
            # Floor block names vary by promoter. Only their count is comparable.
            sizes = len(self.blocks), len(other.blocks)
            diff += (
                1
                - min(sizes) / max(sizes)
                + 1
                - len(self.lower & other.lower) / len(self.lower | other.lower)
                + 1
                - len(self.upper & other.upper) / len(self.upper | other.upper)
            ) / 3
        return diff


def read_catalog(path=CATALOG):
    layouts = {}
    with path.open(encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            key = r["배치ID"]
            layout = Layout(
                key,
                date.fromisoformat(r["판본확인일"]),
                tuple(date.fromisoformat(d) for d in r["공연일"].split("|")),
                r["플로어유형"],
                tuple(r["플로어구역"].split("|")),
                sections(r["건축2층"], 1, 22),
                sections(r["건축3층"], 23, 52),
            )
            if (
                key in layouts
                or layout.mode not in ("지정석", "스탠딩")
                or layout.published >= min(layout.days)
                or "" in layout.blocks
                or len(set(layout.blocks)) != len(layout.blocks)
            ):
                raise ValueError(f"좌석 자료 확인 필요: {key}")
            layouts[key] = layout
    return layouts


def available(layouts, key, day):
    """Only the exact concert date may use a day-before map."""
    item = layouts.get(key)
    if item and item.published < day and day in item.days:
        return item
    return None


def by_day(layouts):
    dates = {}
    for item in layouts.values():
        for day in item.days:
            if day in dates:
                raise ValueError(f"한 날짜에 여러 배치: {day}")
            dates[day] = item
    return dates


def compare_days(archive, target, training, features="both"):
    if target is None:
        return {}
    return {d: target.distance(archive[d], features) for d in training if d in archive}


def select_park_donors(eligible, layouts, target):
    """Within the baseline's eligible donors, prefer the closest documented layout."""
    archived = by_day(layouts)
    distances = compare_days(archived, target, (s["start"].date() for s in eligible))
    if not distances:
        return eligible
    closest = min(distances.values())
    return [s for s in eligible if distances.get(s["start"].date(), closest) == closest]
