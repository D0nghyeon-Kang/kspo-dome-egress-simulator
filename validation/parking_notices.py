"""공원 공지의 날짜별 회차를 읽어 예정 종료 중첩과 일정 충돌을 확인한다."""

import re
from collections import defaultdict
from dataclasses import replace
from datetime import datetime, timedelta

WEEK = "월화수목금토일"
CLOCK = r"(?:(오전|오후)\s*)?(\d{1,2})시(?:\s*(\d{1,2})분)?"
DATED = re.compile(r"(\d{1,2})월\s*(\d{1,2})일\(([월화수목금토일])\)\s*" + CLOCK)


def clock_text(half, hour, minute):
    h, m = int(hour), int(minute or 0)
    if half:
        if not 1 <= h <= 12:
            return None
        h = h % 12 + (12 if half == "오후" else 0)
    return f"{h:02}:{m:02}" if h < 24 and m < 60 else None


def dated_starts(text, day):
    """공지 전체가 날짜·요일·시간을 명시할 때만 해석한다."""
    if not DATED.search(text) or DATED.sub("", text).strip(" ,\n\t"):
        return None
    result = []
    for month, dom, weekday, half, h, m in DATED.findall(text):
        if (int(month), int(dom)) == (day.month, day.day):
            clock = clock_text(half, h, m)
            if clock is None or weekday != WEEK[day.weekday()]:
                return None
            result.append(clock)
    return sorted(result)


def starts(row, day, rules, holidays):
    text = row["공지_시간원문"].strip()
    weekly = rules.get((row["행사ID"], text))
    if weekly:
        for rule in weekly:
            period, weekdays = rule["월또는월일"], rule["요일"]
            if period in ("*", day.strftime("%m"), day.strftime("%m-%d")) and (
                weekdays == "모두"
                or WEEK[day.weekday()] in weekdays
                or (weekdays == "공휴일" and day in holidays)
            ):
                return rule["시작목록"].split("|")
        return []
    single = re.fullmatch(CLOCK, text)
    if single:
        clock = clock_text(*single.groups())
        return [clock] if clock else None
    return dated_starts(text, day)


def duration(row):
    match = re.fullmatch(
        r"\s*(?:총\s*)?(\d+)\s*분(?:\s*\([^()]*\))?\s*", row["공지_소요시간"]
    )
    return int(match[1]) if match and int(match[1]) > 0 else None


def notices_by_date(rows):
    by_day = defaultdict(dict)
    for r in rows:
        if r["전날까지등록"] == "1":
            by_day[r["날짜"]][r["행사ID"]] = r
    return by_day


def corrected_sessions(events, notices, sessions):
    """별도 평가용. 공지 날짜·요일·시작과 양쪽 러닝타임을 확인할 수 있는 단독 회차만."""
    corrected = []
    for e in events:
        if e.reason != "공지와 KOPIS 시작 불일치·미확인":
            continue
        key = e.day.isoformat()
        venue = [r for r in notices[key].values() if "KSPO DOME" in r["장소"]]
        if len(venue) != 1:
            continue
        row = venue[0]
        times = dated_starts(row["공지_시간원문"], e.day)
        minutes = duration(row)
        if (
            not times
            or len(times) != 1
            or times[0] != row["KSPO_시작시각"]
            or not minutes
            or str(minutes) != sessions[key]["러닝타임_분"]
        ):
            continue
        finish = datetime.fromisoformat(f"{key} {times[0]}") + timedelta(
            minutes=minutes
        )
        corrected.append(
            replace(
                e,
                first_start=times[0],
                last_start=times[0],
                end=finish.strftime("%H:%M"),
                reason="",
                sources="공원 날짜별 공지 " + row["출처"] + " · KOPIS 러닝타임 일치",
            )
        )
    return corrected


def add_overlap(cases, notices, rule_rows, holidays):
    rules = defaultdict(list)
    for r in rule_rows:
        rules[(r["행사ID"], r["확인한공지_시간원문"])].append(r)
    audit = []
    for c in cases:
        day = c.event.day
        nearby = [
            r for r in notices[day.isoformat()].values() if "KSPO DOME" not in r["장소"]
        ]
        overlaps, unknown = 0, 0
        for r in nearby:
            times, mins = starts(r, day, rules, holidays), duration(r)
            known = times is not None and (not times or mins is not None)
            ends = (
                [
                    datetime.fromisoformat(f"{day} {t}") + timedelta(minutes=mins)
                    for t in times
                ]
                if known
                else []
            )
            matched = any(abs(end - c.end) <= timedelta(hours=1) for end in ends)
            overlaps += int(matched)
            unknown += int(not known)
            audit.append(
                {
                    "공연일": day,
                    "DOME예정종료_KST": c.end,
                    "행사ID": r["행사ID"],
                    "주변공연": r["공연명"],
                    "공지등록일": r["목록등록일"],
                    "공지_시간원문": r["공지_시간원문"],
                    "공지_소요시간": r["공지_소요시간"],
                    "예정종료_KST": "|".join(str(x)[:16] for x in ends),
                    "중첩판정": ("중첩" if matched else "중첩 없음")
                    if known
                    else "미확인",
                    "출처": r["출처"],
                }
            )
        if len(nearby) != c.event.nearby:
            raise ValueError(f"{day} 주변 공지 수 불일치")
        c.overlap = None if unknown else overlaps
    return audit
