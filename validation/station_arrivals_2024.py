"""Frozen 2025 arrival-share regression, external retrospective test on 2024 shows."""

import argparse
from datetime import timedelta

import numpy as np
import pandas as pd

from validation import station_gate_share as model
from validation import subway_after_show as rail
from validation.evaluate_unseen_hourly import ARTISTS
from validation.unseen_artist import artist_id

RAW = model.DATA / "raw/station_share_2024"
RAIL24 = RAW / "올림픽공원역_2024.csv.gz"
PARK = model.DATA / "processed/parking/december_2025_holdout"
OUT = model.OUTPUT.parent / "2024_유입검증"
BUDGET, OCCUPANCY, FIXED = 0.78, 2.5, 0.60


def extract_stations(directory):
    """Keep only public station aggregates. The 5 and 9 midnight conventions differ."""
    frames = []
    for line, station, name in [(5, 2556, "역명"), (9, 4136, "역사명")]:
        raw = pd.read_csv(
            directory / f"metro{line}_2024.csv", encoding="cp949", thousands=","
        )
        selected = raw.loc[raw.역번호 == station].copy()
        if not selected[name].str.startswith("올림픽공원").all():
            raise ValueError("올림픽공원역 코드 불일치")
        hours = range(6, 24) if line == 5 else range(24)
        columns = {f"{h:02d}시-{h + 1:02d}시": str(h) for h in hours}
        if line == 5:
            columns["24시 이후"] = "24"
        selected["호선"] = line
        selected["구분"] = selected.구분.str.removeprefix("순")
        frames.append(
            selected[["날짜", "호선", "구분", *columns]].rename(columns=columns)
        )
    data = pd.concat(frames)
    good = data.groupby(["날짜", "호선"])["구분"].transform(
        lambda kinds: sorted(kinds) == ["승차", "하차"]
    )
    if not good.all():
        print(
            "승하차 구분 불일치로 제외",
            data.loc[~good, ["날짜", "호선"]].drop_duplicates().to_dict("records"),
        )
    data = data.loc[good]
    data.to_csv(RAIL24, index=False, compression={"method": "gzip", "mtime": 0})


def read_2024():
    table = pd.read_csv(RAIL24)
    lookup = {}
    for (line, kind), group in table.groupby(["호선", "구분"]):
        group = group.drop(columns=["호선", "구분"]).set_index("날짜").sort_index()
        if line == 9:
            following = pd.to_datetime(group.index) + pd.Timedelta(days=1)
            group["24"] = group["0"].reindex(following.strftime("%Y-%m-%d")).to_numpy()
        for day, row in group.iterrows():
            key = (rail.STATION9 if line == 9 else rail.STATION5, kind, day)
            lookup[key] = {int(col): n for col, n in row.dropna().items()}
    return lookup


def entry_signal(metro, parking, day, start_hour):
    hours = range(start_hour - 2, start_hour)
    land = metro[(rail.STATION9, "하차", day)]
    end = pd.Timestamp(day) + pd.Timedelta(hours=start_hour)
    slots = pd.date_range(
        end - pd.Timedelta(hours=2), end, inclusive="left", freq="5min"
    )
    bins = parking.reindex(slots)
    if not bins.입차기준일수록.eq(True).all() or bins.입차.isna().any():
        raise ValueError(f"입차 자료 미확인 {day}")
    return np.array([sum(land[h] for h in hours), bins.입차.sum()])


def relative_entry(metro, parking, day, start, refs):
    hour = int(start[:2])
    actual = entry_signal(metro, parking, day, hour)
    excess = actual - np.mean(
        [entry_signal(metro, parking, r, hour) for r in refs], axis=0
    )
    subway, cars = excess
    ratio = subway / (subway + OCCUPANCY * cars) if min(excess) > 0 else np.nan
    return dict(초과하차9_명=subway, 초과입차_대=cars, 유입비중=ratio)


def post_window(metro, parking, day, onset):
    h, m = map(int, onset.split(":"))
    values = []
    for station in (rail.STATION5, rail.STATION9):
        hours = metro[(station, "승차", day)]
        values.append(
            hours[h] * (60 - m) / 60 + sum(hours[i] for i in range(h + 1, 25))
        )
    midnight = pd.Timestamp(day)
    start = midnight + pd.Timedelta(hours=h, minutes=m)
    idx = pd.date_range(
        start, midnight + pd.Timedelta(hours=25), inclusive="left", freq="5min"
    )
    return np.array([*values, parking.loc[idx, "출차"].sum(min_count=len(idx))])


def control_days(available, day):
    earlier = [
        q
        for q in available
        if q < (pd.Timestamp(day) - pd.Timedelta(days=1)).date().isoformat()
    ]
    same = [
        q for q in earlier if pd.Timestamp(q).weekday() == pd.Timestamp(day).weekday()
    ]
    return (same if len(same) >= 3 else earlier)[-8:]


def fit(training):
    if training.투어ID.nunique() < 3:
        raise ValueError("학습 투어 3개 미만")
    weights = np.sqrt(
        1 / training.투어ID.map(training.투어ID.value_counts()).to_numpy()
    )
    design = np.column_stack((np.ones(len(training)), training.유입비중))
    coefficients, _, rank, _ = np.linalg.lstsq(
        design * weights[:, None],
        training.전체관객중역비중_추정.to_numpy() * weights,
        rcond=None,
    )
    if rank != 2:
        raise ValueError("입력 비중 변동 부족")
    return coefficients


def training_rows(parking, calendar):
    src = pd.read_csv(model.OUTPUT).query("판정 == '참고'").copy()
    sessions = pd.read_csv(
        model.DATA / "raw/kopis_v1/kspo_dome_sessions.csv"
    ).set_index("날짜")
    metro = rail.hourly(model.rows(rail.LINE9), model.rows(rail.LINE5))
    rows = []
    for r in src.to_dict("records"):
        day = r["날짜"]
        notice = calendar.loc[day]
        artist = ARTISTS[notice["행사ID"]]
        signal = relative_entry(
            metro,
            parking,
            day,
            sessions.loc[day, "마지막_시작"],
            r["비교일"].split("|"),
        )
        rows.append({**r, **signal, "가수ID": artist_id(artist)})
    out = pd.DataFrame(rows)
    if (
        not out.날짜.str.startswith("2025-").all()
        or not np.isfinite(out.유입비중).all()
    ):
        raise ValueError("2025년 고정 학습 표본 확인 필요")
    return out


def run():
    parking = pd.read_csv(
        PARK / "차량_5분_2024_2025.csv.gz",
        parse_dates=["시각_KST"],
        index_col="시각_KST",
    )
    events = pd.read_csv(
        PARK / "공원_공식일정_2024_2025.csv.gz", dtype=str, keep_default_na=False
    )
    dome = events.loc[events.장소 == "KSPO DOME"].set_index("날짜")
    if not dome.index.is_unique:
        raise ValueError("한 날짜에 여러 DOME 공지")
    train = training_rows(parking, dome)
    coef = fit(train)
    history = train.to_dict("records")
    weight = model.history_weight(history, FIXED / BUDGET)
    keywords = [
        k["키워드"] for k in model.rows(model.DATA / "raw/kopis_v1/audience_groups.csv")
    ]
    metro = read_2024()
    kopis = pd.read_csv(
        model.DATA / "raw/kopis_v1/kspo_dome_sessions_2024.csv"
    ).set_index("날짜")
    occupied = set(events.날짜) | set(kopis.index)
    complete = set(parking.index[parking.입차기준일수록].strftime("%Y-%m-%d"))

    def covered(day):
        d = pd.Timestamp(day)
        return all(
            (d + timedelta(days=i)).date().isoformat() in complete for i in (-1, 0, 1)
        ) and all(
            24 in metro.get((station, "승차", day), {})
            for station in (rail.STATION9, rail.STATION5)
        )

    quiet = [
        d for d in sorted(complete - occupied) if d.startswith("2024-") and covered(d)
    ]
    audit = pd.read_csv(RAW / "2024_차량_회차판정.csv", keep_default_na=False)
    scores = []
    for r in audit.to_dict("records"):
        day = r["공연일"]
        if r["판정"] != "참고일":
            scores.append(dict(공연일=day, 가수=r["가수"], 판정=r["판정"]))
            continue
        notice = dome.loc[day]
        start = max(notice.KSPO_시작시각.split("|"))
        k = kopis.loc[day] if day in kopis.index else None
        tour = k.KOPIS_ID if k is not None else "KSPO-" + notice.행사ID
        row = dict(
            공연일=day,
            가수=r["가수"],
            가수ID=artist_id(r["가수"]),
            투어ID=tour,
            마지막시작=start,
            KOPIS시작=k.마지막_시작 if k is not None else "",
            출차급증시작=r["급증시작"],
            시작근거=notice.출처,
            판정="평가",
        )
        scores.append(row)
        if row["가수ID"] in set(train.가수ID) or tour in set(train.투어ID):
            row["판정"] = "2025년 학습 가수·투어와 중복"
            continue
        refs = control_days(quiet, day)
        if not covered(day) or len(refs) < 3:
            row["판정"] = "날짜 수록 또는 이전 비공연 비교일 부족"
            continue
        row["비교일"] = "|".join(refs)
        row.update(relative_entry(metro, parking, day, start, refs))
        excess = post_window(metro, parking, day, r["급증시작"]) - np.mean(
            [post_window(metro, parking, d, r["급증시작"]) for d in refs], axis=0
        )
        s5, s9, cars = excess
        row.update(초과승차5_명=s5, 초과승차9_명=s9, 초과출차_대=cars)
        if (
            not np.isfinite(excess).all()
            or min(excess) < 0
            or sum(excess) <= 0
            or not np.isfinite(row["유입비중"])
        ):
            row["판정"] = "초과수요 산정 불가"
            continue
        group = "중장년" if any(k in r["가수"] for k in keywords) else "그 밖"
        prior = model.reference_profile(history, pd.Timestamp(day).weekday(), group)
        observed = BUDGET * (s5 + s9) / (s5 + s9 + OCCUPANCY * cars)
        row.update(
            자료역비중=observed,
            기존모델=BUDGET * model.blend(FIXED / BUDGET, prior, weight),
            유입모델=np.clip(coef[0] + coef[1] * row["유입비중"], 0, BUDGET),
            고정60=FIXED,
        )
    OUT.mkdir(parents=True, exist_ok=True)
    train.to_csv(OUT / "2025_고정학습.csv", index=False, encoding="utf-8-sig")
    results = pd.DataFrame(scores)
    held = results.loc[results.판정 == "평가"].copy()
    if held.empty:
        raise ValueError("채점 가능한 독립 공연 없음")
    errors = (
        held[["기존모델", "유입모델", "고정60"]].sub(held.자료역비중, axis=0).abs()
        * 100
    )
    for column in errors:
        results.loc[held.index, column + "_절대오차_pp"] = errors[column]
    results.loc[held.index, "오차감소_pp"] = errors.기존모델 - errors.유입모델
    results.to_csv(OUT / "2024_회차판정과예측.csv", index=False, encoding="utf-8-sig")
    summary = pd.DataFrame(
        {
            "회차평균_MAE_pp": errors.mean(),
            "가수동일가중_MAE_pp": errors.groupby(held.가수ID).mean().mean(),
            "회차수": len(held),
            "가수수": held.가수ID.nunique(),
        }
    )
    summary.to_csv(OUT / "성능비교.csv", encoding="utf-8-sig", index_label="방법")
    print(results.판정.value_counts().to_string(), summary.to_string(), sep="\n")
    print("학습 계수", coef, "개선 회차", sum(errors.유입모델 < errors.기존모델))
    print(
        held[["공연일", "가수", "자료역비중", "기존모델", "유입모델"]].to_string(
            index=False
        )
    )


if __name__ == "__main__":
    from pathlib import Path

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--extract",
        type=Path,
        help="2024년 metro5_2024.csv와 metro9_2024.csv 원본 폴더",
    )
    args = parser.parse_args()
    if args.extract:
        extract_stations(args.extract)
    run()
