"""Build dated examples from park notices, KOPIS sessions and verified 2022–23 parking."""

import json
import re
from collections import defaultdict
from datetime import date

import numpy as np
import pandas as pd

from . import select_encore as model
from .early_parking_archive import OUT, save

b = model.b
ARTISTS = {
    4588: "영탁",
    4596: "임영웅",
    4597: "송골매",
    4598: "THE BOYZ",
    4602: "나훈아",
    4604: "소녀시대",
    4605: "Stray Kids",
    4606: "BLACKPINK",
    4609: "임재범",
    4610: "김호중",
    4614: "영탁",
    4619: "TREASURE",
    4620: "조용필",
    4625: "god",
    4635: "BTOB",
    4638: "나훈아",
    4640: "코난 그레이",
    4643: "싸이",
    4651: "CRUSH",
    4654: "임재범",
    4663: "SEVENTEEN",
    4668: "TOMORROW X TOGETHER",
    4680: "EXO",
    4681: "Red Velvet",
    4682: "송골매",
    4690: "TWICE",
    4699: "THE BOYZ",
    4710: "태연",
    4711: "라우브",
    4716: "ENHYPEN",
    4719: "MONSTA X",
    4720: "Stray Kids",
    4731: "아이유",
    4736: "성시경",
    4739: "김동률",
    4740: "임영웅",
    4742: "샘 스미스",
    4748: "god",
    4753: "NCT127",
    4761: "조용필",
    4763: "TREASURE",
    4769: "THE BOYZ",
    4772: "성시경",
    4773: "싸이",
}
# Same tour/encore, independently of KOPIS production IDs. Artist exclusion also covers cross-year shows.
ENCORES = {4614: 4588, 4638: 4602, 4654: 4609, 4682: 4597, 4769: 4699}
HOLIDAYS = {
    date.fromisoformat(f"{year}-{md}")
    for year, mds in {
        2022: "01-01 01-31 02-01 02-02 03-01 03-09 05-05 05-08 06-01 06-06 08-15 09-09 09-10 09-11 09-12 10-03 10-09 10-10 12-25",
        2023: "01-01 01-21 01-22 01-23 01-24 03-01 05-05 05-27 05-29 06-06 08-15 09-28 09-29 09-30 10-02 10-03 10-09 12-25",
    }.items()
    for md in mds.split()
}
WEEK = "월화수목금토일"


def slots(notice, day):
    result = []
    for segment in (notice["tm"] or "").replace(";", ":").split("/"):
        clocks = re.findall(r"\b\d{1,2}:\d{2}\b", segment)
        numbered = re.findall(r"(\d{1,2})\(([월화수목금토일])\)", segment)
        weekdays = re.findall(r"\(([월화수목금토일])\)", segment)
        if numbered and (str(day.day), WEEK[day.weekday()]) not in numbered:
            continue
        if weekdays and WEEK[day.weekday()] not in weekdays:
            continue
        result.extend(clocks)
    return result


def has_performance(notice, day):
    """Apply non-DOME run exceptions from the official notice's tm field."""
    k, w = notice["evtSeq"], day.weekday()
    if k in {4533, 4536, 4543, 4569, 4616, 4649, 4686, 4704}:
        return w != 0
    if k == 4534:
        return w >= 2 or day == date(2022, 3, 1)
    if k == 4546:
        return w >= 4 or day in HOLIDAYS
    if k in {4567, 4714}:
        return w >= 5 or day in HOLIDAYS
    if k == 4607:
        return (w >= 3 or day in HOLIDAYS) and day not in {
            date(2022, 9, 15),
            date(2022, 9, 16),
        }
    if k == 4624:
        return w >= 3 or day in {date(2022, 12, 27), date(2022, 12, 28)}
    if k in {4698, 4706}:
        return w >= 2 or day in HOLIDAYS
    if k == 4751:
        return w >= 5
    if k == 4758:
        return w >= 2
    return True


def calendar():
    notices = {
        r["evtSeq"]: r
        for f in sorted((model.EARLY / "calendar").glob("*.json"))
        for group in json.loads(f.read_text())
        for r in group
    }
    sessions = pd.concat(
        [
            pd.read_csv(model.EARLY / f"KSPO_KOPIS_{year}.csv", dtype=str).fillna("")
            for year in [2022, 2023]
        ],
        ignore_index=True,
    )
    if sessions.날짜.duplicated().any():
        raise ValueError("multiple KOPIS productions on one date")
    sessions = sessions.set_index("날짜").to_dict("index")
    park_days = {date.fromisoformat(ds) for ds in sessions}
    neighbors = defaultdict(set)
    shows = {}
    for k, r in notices.items():
        if k == 4706:  # Same venue, title, dates and hours as 4698.
            continue
        for stamp in pd.date_range(
            max(r["beginDt"], "2022-01-01"), min(r["endDt"], "2023-12-31")
        ):
            d, ds = stamp.date(), str(stamp.date())
            if "02" not in r["plcItem"].split(","):
                if has_performance(r, d):
                    park_days.add(d)
                    if r["regDate"][:10] < ds:
                        neighbors[ds].add(k)
                continue
            times = slots(r, d)
            # The notice prints Sunday for Sep 12; its day number and 17:00 match the dated KOPIS session.
            if (
                (k, ds) == (4597, "2022-09-12")
                and "12(일) 17:00" in r["tm"]
                and sessions.get(ds, {}).get("마지막_시작") == "17:00"
            ):
                times = ["17:00"]
            if not times:
                continue
            park_days.add(d)
            if ds in shows:
                raise ValueError(f"ambiguous park notice {ds}")
            artist = b.u.artist_id(ARTISTS.get(k, ""))
            s = sessions.get(ds, {})
            mins = b.duration(r.get("ndTm") or "")
            kmins = int(s["러닝타임_분"]) if s.get("러닝타임_분") else None
            reason = ""
            if not artist or r["plcItem"] != "02":
                reason = "단일 주가수·장소 미확인"
            elif len(times) != 1:
                reason = "다회차"
            elif r["regDate"][:10] >= ds:
                reason = "전날까지 공식 공지 없음"
            elif s and (
                s["회차수"] != "1"
                or s["마지막_시작"] != times[0]
                or (mins and kmins and mins != kmins)
            ):
                reason = "공원·KOPIS 일정 불일치"
            elif not (mins or kmins):
                reason = "예정 소요시간 미확인"
            start = pd.Timestamp(f"{ds} {times[-1]}")
            end = (
                start + pd.Timedelta(minutes=mins or kmins) if (mins or kmins) else None
            )
            if not reason and end.minute % 5:
                reason = "5분 경계 밖 종료"
            shows[ds] = dict(
                공연일=ds,
                공연명=r["title"],
                가수ID=artist,
                투어ID=f"KSPO-{ENCORES.get(k, k)}",
                KOPIS_ID=s.get("KOPIS_ID", ""),
                시작=start,
                종료=end,
                종료근거=b.PRIMARY if mins else "KOPIS 예정 종료",
                출처=f"https://www.ksponco.or.kr/olympicpark/eventInfo/eventInfoView.es?evtSeq={k}",
                판정=reason,
            )
    for ds, s in sessions.items():
        if ds not in shows:
            shows[ds] = dict(
                공연일=ds,
                공연명=s["공연명"],
                KOPIS_ID=s["KOPIS_ID"],
                판정="해당 일자 공원 일정 대조 불가",
            )
    for ds, r in shows.items():
        r["주변행사수"] = len(neighbors[ds])
    return shows, park_days


def training_inputs():
    traffic = pd.read_csv(
        OUT / "차량_5분_2022_2023.csv.gz", index_col=0, parse_dates=True
    )
    # An admission partition that is missing the preceding day loses overnight visits.
    present = traffic.입차기준일수록.resample("D").first()
    covered = present & present.shift(1, fill_value=False)
    traffic["입차기준일수록"] = covered.reindex(traffic.index.normalize()).to_numpy()
    weather = json.loads((model.EARLY / "gfs_day1_2022_2023.json").read_text())
    hourly = (
        pd.DataFrame(weather["hourly"])
        .set_index("time")
        .rename(
            columns={
                "temperature_2m_previous_day1": "기온_전날예보",
                "precipitation_previous_day1": "강수_전날예보",
            }
        )
    )
    hourly.index = pd.to_datetime(hourly.index)
    assert weather["utc_offset_seconds"] == 32400 and hourly.index.equals(
        pd.date_range("2022-01-01", "2023-12-31 23:00", freq="h")
    )
    for name in b.NOW[1:]:
        hourly[name.removeprefix("직전_")] = (
            np.nan
        )  # these start-time features are not used by this model
    shows, park_days = calendar()
    allowed = set(covered.index[covered].date) - park_days
    return shows, traffic, hourly, allowed, park_days


def build():
    data = model.ParkingData()
    shows, traffic, hourly, allowed, park_days = training_inputs()
    features, curves = [], []
    for ds, r in sorted(shows.items()):
        if r["판정"]:
            continue
        if (
            r["가수ID"] in set(data.test.가수ID)
            or r["투어ID"] in set(data.test.투어ID)
            or r["KOPIS_ID"] in set(data.test.투어ID)
            or b.HELD_NAMES.search(r["공연명"])
        ):
            r["판정"] = "12월 검증 가수·투어 제외"
            continue
        try:
            case, x, refs = b.make_case(
                r, traffic, hourly, allowed, park_days, HOLIDAYS, training=True
            )
        except ValueError as error:
            if str(error) not in {
                "과거 비교일 없음",
                "당일 입차 기준일 미확인",
                "종료 후 3시간 출차 범위 불완전",
            }:
                raise
            r["판정"] = str(error)
            continue
        assert len(case.observed) == 36 and all(str(d) < ds for d in refs)
        r["평시참조일"] = "|".join(map(str, refs))
        r["판정"] = "학습"
        features.append(
            dict(
                공연일=ds,
                가수ID=r["가수ID"],
                투어ID=r["투어ID"],
                유형표시=model.show_kind(r["공연명"]),
                **{name: x[name] for name in b.BASE},
            )
        )
        curves.extend(
            dict(공연일=ds, 종료후_분=5 * i, 출차_대=int(value))
            for i, value in enumerate(case.observed)
        )
    save(pd.DataFrame(shows.values()).sort_values("공연일"), "공연일정_학습판정.csv")
    save(pd.DataFrame(features), "추가_공연별학습입력.csv")
    save(pd.DataFrame(curves), "추가_공연별5분출차.csv")


if __name__ == "__main__":
    build()
