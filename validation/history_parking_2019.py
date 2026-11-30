"""Build 2019 training rows from licensed monthly releases and dated park schedules."""

import argparse
import hashlib
import re
from collections import defaultdict
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from . import kopis_shows, parking_context as context, select_encore as model
from .early_parking_archive import COLS

OUT = model.e.INPUT / "2019년_차량추가"
RAW = model.e.RAW / "history_2019"
HOLIDAYS = {date(2019, 10, 3), date(2019, 10, 9), date(2019, 12, 25)}
PARK_URL = "https://www.ksponco.or.kr/olympicpark/eventInfo/eventInfoView.es?evtSeq="
WINNER_TICKET = "https://en.trippose.com/performance/2019-winner-cross-tour-in-seoul"
PARK_HYO_SHIN_TICKET = "https://nol.yanolja.com/ticket/products/19005954"
IU_SEATS = "https://news.sbs.co.kr/news/endPage.do?news_id=N1005494145"
ARTISTS = {
    3889: ("박효신", "PF150234"),
    3910: ("EXO", "PF150889"),
    4009: ("SUPER JUNIOR", "PF154039"),
    4028: ("WINNER", "PF154925"),
    4054: ("AB6IX", "PF156300"),
    4030: ("NU'EST", ""),
    4053: ("아이유", "PF156553"),
    4007: ("이승환", "PF153840"),
    4052: ("나훈아", "PF156624"),
    4067: ("싸이", "PF157681"),
    4078: ("EXO", "PF161882"),
}


def save(table, name):
    OUT.mkdir(parents=True, exist_ok=True)
    table.to_csv(OUT / name, index=False, encoding="utf-8-sig")


def audit(downloads):
    files, pieces = [], []
    for release in ("201910", "201911", "201912"):
        path = downloads / f"KS_OLPARK_VHCLE_USE_STTUS_{release}.csv"
        frame = pd.read_csv(path, dtype=str, keep_default_na=False)
        if list(frame) != COLS:
            raise ValueError(f"{release} 차량 파일 열 불일치")
        missing = frame.eq("")
        if missing[COLS[:4]].any().any() or not missing[COLS[4]].equals(
            missing[COLS[5]]
        ):
            raise ValueError(f"{release} 필수 입력 또는 출차 쌍 누락")
        inside = frame.duplicated()
        enter = pd.to_datetime(frame[COLS[2]])
        leave = pd.to_datetime(frame[COLS[4]].replace("", np.nan))
        if (
            not frame[COLS[0]].eq(frame[COLS[2]].str[:10]).all()
            or (leave < enter).any()
        ):
            raise ValueError(f"{release} 입출차 시각 역전 또는 기준일 불일치")
        with path.open("rb") as fp:
            digest = hashlib.file_digest(fp, "sha256").hexdigest()
        files.append(
            dict(
                상품연월=release,
                SHA256=digest,
                원본행=len(frame),
                실제입차월="|".join(sorted(frame[COLS[0]].str[:7].unique())),
                수록일수=frame[COLS[0]].nunique(),
                입차최초=enter.min(),
                입차최종=enter.max(),
                출차최초=leave.min(),
                출차최종=leave.max(),
                출차시각미상=int(leave.isna().sum()),
                출차확인=int(leave.notna().sum()),
                파일내중복=int(inside.sum()),
            )
        )
        pieces.append(frame.loc[~inside].assign(상품연월=release))
    records = pd.concat(pieces, ignore_index=True)
    repeated = records.duplicated(COLS)
    for item in files:
        item["파일간중복"] = int(
            (repeated & records.상품연월.eq(item["상품연월"])).sum()
        )
    records = records.loc[~repeated]
    save(pd.DataFrame(files), "원본3개_수록범위.csv")
    dates = pd.to_datetime(records[COLS[0]])
    entered = pd.to_datetime(records[COLS[2]])
    exited = pd.to_datetime(records[COLS[4]].replace("", np.nan))
    if set(dates.dt.year) != {2019} or not exited.dropna().dt.year.eq(2019).all():
        raise ValueError("실제 연도 검토 필요")
    grid = pd.date_range("2019-07-01", "2020-01-01", inclusive="left", freq="5min")
    traffic = pd.DataFrame(index=grid)
    for col, times in [("입차", entered), ("출차", exited)]:
        counts = times.dropna().dt.floor("5min").value_counts()
        if len(counts.index.difference(grid)):
            raise ValueError("집계 구간 밖의 차량 기록")
        traffic[col] = counts.reindex(grid, fill_value=0)
    daily = traffic.resample("D").sum()
    known = daily.index.isin(dates.unique())
    daily["입차중출차시각미상"] = (
        dates[exited.isna()].value_counts().reindex(daily.index, fill_value=0)
    )
    daily["입차자료상태"] = np.where(known, "수록", "미확인")
    daily.loc[~known, ["입차", "입차중출차시각미상"]] = np.nan
    daily.loc[~known & daily.출차.eq(0), "출차"] = np.nan
    save(daily.rename_axis("날짜").reset_index(), "실제날짜별_확인차량.csv")
    np.testing.assert_equal(
        [daily.입차.sum(), daily.출차.sum()], [len(records), exited.count()]
    )
    # Month files are partitioned by admission. Require a prior observed day for overnight stays.
    known = pd.Series(known, index=daily.index)
    covered = known & known.shift(1, fill_value=False)
    traffic["입차기준일수록"] = covered.reindex(grid.normalize()).to_numpy()
    present = known.reindex(grid.normalize()).to_numpy()
    traffic.loc[~present, "입차"] = np.nan
    traffic.loc[~present & traffic.출차.eq(0), "출차"] = np.nan
    traffic.rename_axis("시각_KST").to_csv(
        OUT / "차량_5분_2019.csv.gz", encoding="utf-8-sig"
    )
    return traffic


def park_slots(row, day):
    """Explicit exceptions to the park's day-of-week or comma-separated schedules."""
    k, w = row.evtSeq, day.weekday()
    if k == 3889:
        return {5: ["20:00"], 7: ["18:00"], 11: ["20:00"], 13: ["19:00"]}.get(
            day.day, []
        )
    if k == 3910:
        for segment in row.tm.split("/"):
            dates, weekday, clock = re.fullmatch(
                r"([0-9,]+)\(([월화수목금토일])\)\s*(" + context.CLOCK + ")",
                segment.strip(),
            ).groups()
            if day.day in map(int, dates.split(",")) and weekday == context.WEEK[w]:
                return [clock]
        return []
    if k == 4067:
        return ["23:42"] if day.day in {20, 21, 22, 24} else []
    if k == 4008:
        if day == date(2019, 10, 22):
            return ["20:00"]
        return (
            [],
            ["14:30"],
            ["14:30", "20:00"],
            ["20:00"],
            ["14:30", "20:00"],
            ["14:30", "19:30"],
            ["15:00"],
        )[w]
    if k == 3894:
        if w == 0:
            return []
        return ["11:00", "14:00", "16:00"] if w >= 5 else ["11:00", "14:00"]
    if k == 3911:
        if w == 0:
            return []
        return ["18:00"] if w >= 5 else ["19:00"]
    if k == 4032:
        return {5: ["19:00"], 6: ["18:00"]}.get(w, [])
    if re.fullmatch(r"\s*\d{1,2}:\d{2}(?:\s*/\s*\d{1,2}:\d{2})+\s*", row.tm):
        return re.findall(context.CLOCK, row.tm)
    return context.starts(
        {"행사ID": str(k), "공지_시간원문": row.tm}, day, {}, HOLIDAYS
    )


def schedule():
    notices = pd.read_csv(
        RAW / "park_notices.csv", dtype={"plcItem": str}, keep_default_na=False
    )
    records = pd.read_csv(
        RAW / "kopis.csv", dtype=str, keep_default_na=False
    ).set_index("mt20id")
    park_days, candidates, neighbors = set(), {}, defaultdict(list)
    sessions = {
        pid: kopis_shows.sessions(r.prfpdfrom, r.prfpdto, r.dtguidance)
        for pid, r in records.iterrows()
    }
    # Exclude all corroborated park sessions from the non-event controls. The LOVERS ticket lists the actual dates.
    for pid, days in sessions.items():
        if pid != "PF150234":
            park_days.update(days)
    for r in notices.itertuples():
        for stamp in pd.date_range(
            max(r.beginDt, "2019-07-01"), min(r.endDt, "2019-12-31")
        ):
            day, ds = stamp.date(), str(stamp.date())
            clocks = park_slots(r, day)
            if clocks == []:
                continue
            park_days.add(day)
            if r.plcItem != "02":
                if r.regDate[:10] < ds:
                    neighbors[ds].append((r, clocks))
                continue
            artist, pid = ARTISTS[r.evtSeq]
            mins = model.b.duration(re.sub(r"^\s*약\s*", "", r.ndTm))
            source = PARK_URL + str(r.evtSeq)
            runtime_source = source if mins else ""
            if pid:
                detail = records.loc[pid]
                if "체조" not in detail.fcltynm or sessions[pid].get(day) != clocks:
                    raise ValueError(f"{ds} 공원·KOPIS 장소 또는 시작 불일치")
                other = kopis_shows.runtime_min(detail.prfruntime)
                if mins and other and mins != other:
                    raise ValueError(f"{ds} 예정 소요시간 불일치")
                if other and not mins:
                    mins, runtime_source = other, pid
            # The advance ticket schedule gives a closing time specifically for Saturday.
            if r.evtSeq == 4028 and ds == "2019-10-26":
                mins, runtime_source = 180, WINNER_TICKET
            if (
                not clocks
                or len(clocks) != 1
                or ds in candidates
                or r.regDate[:10] >= ds
            ):
                raise ValueError(f"{ds} 공지 확인 필요")
            start = pd.Timestamp(f"{ds} {clocks[0]}")
            candidates[ds] = dict(
                공연일=ds,
                공연명=r.title,
                가수ID=model.b.u.artist_id(artist),
                투어ID=f"KSPO-{3910 if r.evtSeq == 4078 else r.evtSeq}",
                KOPIS_ID=pid,
                시작=start,
                종료=start + pd.Timedelta(minutes=mins) if mins else pd.NaT,
                출처=source,
                종료근거=runtime_source,
                날짜보조근거=PARK_HYO_SHIN_TICKET if r.evtSeq == 3889 else "",
                판정="" if mins else "예정 소요시간 미확인",
            )
    # Another KSPO DOME title appears only in KOPIS, with no advertised runtime.
    extra = "PF150262"
    for day, clocks in sessions[extra].items():
        ds = str(day)
        if ds in candidates:
            raise ValueError(ds)
        candidates[ds] = dict(
            공연일=ds,
            공연명=records.at[extra, "prfnm"],
            가수ID="박효신",
            투어ID=extra,
            KOPIS_ID=extra,
            시작=pd.Timestamp(f"{ds} {clocks[0]}"),
            종료=pd.NaT,
            출처="https://www.kopis.or.kr/por/db/pblprfr/pblprfrView.do?mt20Id="
            + extra,
            종료근거="",
            판정="예정 소요시간 미확인",
        )
    return candidates, park_days, neighbors


def build(downloads):
    traffic = audit(downloads)
    shows, park_days, neighbors = schedule()
    covered = traffic.입차기준일수록.resample("D").first()
    allowed = set(covered.loc[covered].index.date) - park_days
    hourly = pd.DataFrame(
        np.nan,
        index=pd.date_range(traffic.index.min(), traffic.index.max(), freq="h"),
        columns=[
            "기온_전날예보",
            "강수_전날예보",
            *[n.removeprefix("직전_") for n in model.b.NOW[1:]],
        ],
    )
    features, curves, contexts = [], [], []
    for ds, r in sorted(shows.items()):
        day = pd.Timestamp(ds)
        r["주변행사수"] = len(neighbors[ds])
        if day.month == 12 and not covered[day]:
            r["판정"] = "12월 차량 자료 미수록"
        if r["판정"]:
            continue
        # Controls come from the same contiguous release block, strictly before the show.
        eligible = {d for d in allowed if (d.month == 7) == (day.month == 7)}
        try:
            case, x, refs = model.b.make_case(
                r, traffic, hourly, eligible, park_days, HOLIDAYS, training=True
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
        r.update(판정="학습", 평시참조일="|".join(map(str, refs)))
        features.append(
            dict(
                공연일=ds,
                가수ID=r["가수ID"],
                투어ID=r["투어ID"],
                유형표시=model.show_kind(r["공연명"]),
                **{key: x[key] for key in model.b.BASE},
            )
        )
        curves.extend(
            dict(공연일=ds, 종료후_분=i * 5, 출차_대=int(v))
            for i, v in enumerate(case.observed)
        )
        ends, unknown = [], 0
        for neighbor, clocks in neighbors[ds]:
            duration = model.b.duration(neighbor.ndTm)
            if duration is None or clocks is None:
                unknown += 1
            else:
                ends.extend(
                    pd.Timestamp(f"{ds} {t}") + pd.Timedelta(minutes=duration)
                    for t in clocks
                )
        iu = r["KOPIS_ID"] == "PF156553"
        contexts.append(
            dict(
                공연일=ds,
                가수ID=r["가수ID"],
                투어ID=r["투어ID"],
                예정종료_KST=r["종료"],
                회당규모_석=14000 if iu else np.nan,
                좌석출처=IU_SEATS if iu else "",
                주변행사수=len(neighbors[ds]),
                주변종료미확인수=unknown,
                주변예정종료_KST="|".join(str(t)[:16] for t in ends),
                **dict(
                    zip(
                        context.TIMING,
                        context.timing(None if unknown else ends, r["종료"]),
                        strict=True,
                    )
                ),
            )
        )
    save(pd.DataFrame(shows.values()).sort_values("공연일"), "공연일정_학습판정.csv")
    save(pd.DataFrame(features), "추가_공연별학습입력.csv")
    save(pd.DataFrame(curves), "추가_공연별5분출차.csv")
    save(pd.DataFrame(contexts), "공연전_입력.csv")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--downloads", type=Path, default=Path.home() / "Downloads")
    build(parser.parse_args().downloads)
