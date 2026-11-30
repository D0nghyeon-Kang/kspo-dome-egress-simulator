"""Reconstruct vehicles still in the park immediately before concert start, by entry gate."""

import argparse
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.csv as arrow_csv

from . import parking_intake as intake, select_encore as model

ROOT = model.e.INPUT
OUT = ROOT / "시작직전_잔류차량"
GATES = ["동2", "북2", "남2", "서2", "남3", "남4", "서1", "회관"]
ONE_DAY = pd.Timedelta(days=1)
FULL = "수록입차중_잔류확인_대"
RECENT = "직전24시간입차중_잔류확인_대"
UNKNOWN = "직전24시간입차중_출차미상_대"


def admitted():
    return (
        pd.concat([intake.traffic(True), intake.traffic(False)], verify_integrity=True)
        .입차.resample("D")
        .sum()
        .gt(0)
    )


def calendar():
    meta = pd.concat(
        pd.read_csv(path, index_col="공연일")
        for path in [
            ROOT / "2019년_차량추가/공연일정_학습판정.csv",
            model.EARLY_PARKING / "공연일정_학습판정.csv",
            ROOT / "전체공연_학습판정.csv",
        ]
    )
    blocked = set(pd.to_datetime(meta.index))
    for name in ("kspo_dome_sessions.csv", "kspo_dome_sessions_2024.csv"):
        blocked.update(pd.to_datetime(pd.read_csv(model.e.RAW / name).날짜))
    # Includes productions restored to the historical archive after the December split.
    data = model.ParkingData((2022, 2023), returning_history=True)
    cases = data.meta.loc[
        data.train.index.union(data.test.index), ["시작", "가수ID", "투어ID"]
    ]
    early = pd.read_csv(
        ROOT / "2019년_차량추가/추가_공연별학습입력.csv", index_col="공연일"
    )
    return pd.concat(
        [meta.loc[early.index, cases.columns], cases]
    ).sort_index(), blocked


def controls(start, good_days, blocked):
    limit = min(start.normalize(), model.b.CUT)
    return [
        d
        for d in good_days
        if start.normalize() - pd.Timedelta(weeks=52) <= d < limit
        and d.weekday() == start.weekday()
        and d not in blocked
    ][-8:]


def layout():
    cases, blocked = calendar()
    present = admitted()
    good = present & present.shift(1, fill_value=False)
    good_days = good.index[good]
    refs = {}
    times = set(pd.to_datetime(cases.시작))
    for day, event in cases.iterrows():
        start = pd.Timestamp(event.시작)
        clock = start - start.normalize()
        refs[day] = [d + clock for d in controls(start, good_days, blocked)]
        times.update(refs[day])
    return cases, refs, pd.DatetimeIndex(sorted(times)), good


def interval_counts(clocks, entered, end):
    """Count enter < cutoff <= end. Both entry and departure logs stop before cutoff."""
    left = clocks.searchsorted(entered, side="right")
    right = clocks.searchsorted(end, side="right")
    n = len(clocks) + 1
    return np.cumsum(np.bincount(left, minlength=n) - np.bincount(right, minlength=n))[
        :-1
    ]


def save(frame, name):
    frame.to_csv(OUT / name, index=False, encoding="utf-8-sig")


def rebuild(directory):
    parts = pd.read_csv(model.e.RAW / "parking_stock_partitions.csv")
    if not parts.실제입차월.is_unique:
        raise ValueError("실제 입차월 원본 중복")
    cases, refs, clocks, good = layout()
    stock = np.zeros((len(clocks), len(GATES), 3), dtype=np.int64)
    counts = {}
    expected = pd.concat(
        [intake.traffic(True), intake.traffic(False)], verify_integrity=True
    ).입차
    logs = []
    for filename, group in parts.groupby("원본"):
        df = arrow_csv.read_csv(directory / filename).to_pandas()
        cols = [
            "DAY_ORD_VALUE",
            "VHCLE_IDNTF_HASHCD_VALUE",
            "ENTVHCL_DT",
            "ENTVHCL_DOOR_NM",
            "LVVHCL_DT",
            "LVVHCL_DOOR_NM",
        ]
        if list(df) != cols:
            raise ValueError(f"원본 열 불일치 {filename}")
        # The manifest selects one audited release per actual admission month.
        df = df.drop_duplicates()
        dates = pd.to_datetime(df.DAY_ORD_VALUE)
        if not df.ENTVHCL_DT.dt.normalize().eq(dates).all():
            raise ValueError(f"입차 기준일 불일치 {filename}")
        for month in group.실제입차월:
            since = pd.Timestamp(month)
            until = since + pd.offsets.MonthBegin(1)
            rows = df.loc[dates.between(since, until, inclusive="left")]
            if (
                rows.empty
                or rows.ENTVHCL_DOOR_NM.isna().any()
                or not set(rows.ENTVHCL_DOOR_NM).issubset(GATES)
                or (rows.LVVHCL_DT < rows.ENTVHCL_DT).any()
            ):
                raise ValueError(f"입차문·시각 확인 필요 {month}")
            observed = rows.ENTVHCL_DT.dt.floor("5min").value_counts()
            grid = expected.loc[since : until - pd.Timedelta(minutes=5)]
            np.testing.assert_array_equal(
                observed.reindex(grid.index, fill_value=0), grid.fillna(0)
            )
            # Exit gate and vehicle identifiers never enter a forecast.
            for gate, visits in rows.groupby("ENTVHCL_DOOR_NM"):
                i = GATES.index(gate)
                known = visits.dropna(subset=["LVVHCL_DT"])
                en, ex = known.ENTVHCL_DT, known.LVVHCL_DT
                stock[:, i, 0] += interval_counts(clocks, en, ex)
                stock[:, i, 1] += interval_counts(
                    clocks, en, ex.where(ex < en + ONE_DAY, en + ONE_DAY)
                )
                unknown = visits.loc[visits.LVVHCL_DT.isna(), "ENTVHCL_DT"]
                stock[:, i, 2] += interval_counts(clocks, unknown, unknown + ONE_DAY)
            # Mark ambiguous years for the full-history stock. Never classify an
            # admission with no exit record as permanently parked.
            counts[since.year] = counts.get(since.year, 0) + int(
                rows.LVVHCL_DT.isna().sum()
            )
            logs.append(
                dict(
                    실제입차월=month,
                    원본=filename,
                    수록입차일수=rows.ENTVHCL_DT.dt.date.nunique(),
                    입차건수=len(rows),
                    출차시각미상=int(rows.LVVHCL_DT.isna().sum()),
                )
            )
    snapshots = pd.DataFrame(
        stock.reshape(-1, 3),
        index=pd.MultiIndex.from_product(
            [clocks, GATES], names=["기준시각_KST", "입차문"]
        ),
        columns=[FULL, RECENT, UNKNOWN],
    )
    if (stock < 0).any() or (stock[:, :, 0] < stock[:, :, 1]).any():
        raise ValueError("잔류 대수 불일치")
    event_rows = []
    for day, event in cases.iterrows():
        now = pd.Timestamp(event.시작)
        cur = snapshots.loc[now]
        control_times = refs[day]
        expected_stock = (
            snapshots.loc[(control_times, slice(None)), :]
            .groupby(level="입차문")
            .mean()
            if control_times
            else pd.DataFrame(np.nan, index=GATES, columns=cur.columns)
        )
        recent_ok = bool(good.get(now.normalize(), False))
        # Require both current and matched control admission coverage.
        eligible = (
            recent_ok
            and bool(control_times)
            and not counts[now.year]
            and all(not counts[d.year] for d in control_times)
        )
        for gate, row in cur.iterrows():
            full, recent = row[FULL], row[RECENT]
            normal = expected_stock.loc[gate]
            event_rows.append(
                dict(
                    공연일=day,
                    시작_KST=now,
                    가수ID=event.가수ID,
                    투어ID=event.투어ID,
                    입차문=gate,
                    **{FULL: full, RECENT: recent, UNKNOWN: row[UNKNOWN]},
                    평시수록잔류_대=normal[FULL],
                    초과수록잔류_대=full - normal[FULL],
                    평시24시간잔류_대=normal[RECENT],
                    초과24시간잔류_대=recent - normal[RECENT],
                    직전24시간입차일수록=recent_ok,
                    모델입력가능=eligible,
                    평시일수=len(control_times),
                    평시참조일="|".join(d.strftime("%Y-%m-%d") for d in control_times),
                )
            )
    OUT.mkdir(exist_ok=True)
    save(pd.DataFrame(logs).sort_values("실제입차월"), "원본수록과_검산.csv")
    save(snapshots.reset_index(), "시작시각과_비공연일_입차문별잔류.csv.gz")
    by_gate = pd.DataFrame(event_rows)
    save(by_gate, "공연별_입차문잔류.csv")
    measures = [
        FULL,
        RECENT,
        UNKNOWN,
        "평시수록잔류_대",
        "초과수록잔류_대",
        "평시24시간잔류_대",
        "초과24시간잔류_대",
    ]
    totals = by_gate.groupby("공연일")[measures].sum(min_count=1)
    info = (
        by_gate.drop_duplicates("공연일")
        .set_index("공연일")
        .drop(columns=[*measures, "입차문"])
    )
    totals["직전24시간입차중_잔류가능최대_대"] = (
        totals[RECENT] + totals[UNKNOWN]
    ).where(info.직전24시간입차일수록)
    save(
        info.join(totals, validate="one_to_one").reset_index(),
        "공연별_공원전체잔류.csv",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--raw-dir", type=Path, required=True, help="월별 차량 CSV 보관 경로"
    )
    rebuild(parser.parse_args().raw_dir)
