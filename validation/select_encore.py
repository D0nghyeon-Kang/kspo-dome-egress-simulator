"""Choose a delay scenario before a concert and estimate the fixed-window parking demand."""

import argparse
import json
import re
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

if __package__:
    from . import encore_parking as e
else:
    import encore_parking as e

b = e.base
OUT = e.INPUT / "공연전_선택과총량"
EARLY = e.RAW / "history_2022_2023"
EARLY_PARKING = e.INPUT / "2022_2023_차량추가"
RETURNING = e.INPUT / "이전연도_같은가수"
ARTIST_CURVE = "이전 연도 동일 가수·투어 보정"
BASE, ALWAYS, GATE, JOINT, ONLY25 = (
    "기존",
    "전회차 지연",
    "선택만",
    "선택+독립총량",
    "선택+독립총량_2025종료근거만",
)
TOTAL = "독립총량만"
RECENT_VOLUME = "선택+2025단독총량"
METHODS = [BASE, ALWAYS, GATE, TOTAL, JOINT, ONLY25, RECENT_VOLUME]


# Fixed scales in minutes/hours/events; no December label is used to choose them.
def show_kind(title):
    return bool(
        re.search(
            r"encore|앵콜|앙코르|팬미팅|팬콘|fan\s*(meeting|concert|con\b)", title, re.I
        )
    )


def sources(meta):
    recent = e.clocks(pd.read_csv(e.RAW / "encore_clocks_predec_2025.csv"), meta)
    recent["사용가능일"] = (
        pd.to_datetime(recent.최종수정일_UTC) + pd.Timedelta(days=2)
    ).dt.strftime("%Y-%m-%d")
    recent["지연30분이상"] = recent.공지대비지연_분.ge(30)
    recent["러닝타임"] = (
        pd.to_datetime(recent.종료) - pd.to_datetime(recent.시작)
    ).dt.total_seconds() / 60
    recent["유형표시"] = meta.loc[recent.index, "공연명"].map(show_kind)
    recent["근거형태"] = "세트리스트 종료시각"
    notices = {
        int(r["evtSeq"]): r
        for f in (EARLY / "calendar").glob("*.json")
        for group in json.loads(f.read_text())
        for r in group
    }
    old = pd.read_csv(EARLY / "overrun_sources.csv").set_index("공연일")
    for day, row in old.iterrows():
        notice = notices[int(row.행사ID)]
        if not (
            notice["regDate"][:10] < day
            and notice["beginDt"] <= day <= notice["endDt"]
            and "02" in notice["plcItem"].split(",")
            and row.시작 in notice["tm"]
        ):
            raise ValueError(day)
        duration = b.duration(notice["ndTm"])
        actual = (
            (
                pd.Timestamp(day + " " + row.종료시각)
                - pd.Timestamp(day + " " + row.시작)
            ).total_seconds()
            / 60
            if pd.notna(row.종료시각)
            else row.기록소요_분
        )
        if "하한" in row.근거형태 and actual - duration < 30:
            raise ValueError("하한으로 분류 불가")
        old.loc[
            day,
            [
                "투어ID",
                "러닝타임",
                "유형표시",
                "지연30분이상",
                "공지대비지연_분",
                "출처",
            ],
        ] = [
            "KSPO-" + str(int(row.행사ID)),
            duration,
            show_kind(notice["title"]),
            actual - duration >= 30,
            np.nan if "하한" in row.근거형태 else actual - duration,
            "https://www.ksponco.or.kr/olympicpark/eventInfo/eventInfoView.es?evtSeq="
            + str(int(row.행사ID)),
        ]
    cols = [
        "가수ID",
        "투어ID",
        "러닝타임",
        "유형표시",
        "지연30분이상",
        "공지대비지연_분",
        "근거형태",
        "사용가능일",
        "출처",
        "관람기록URL",
    ]
    return pd.concat([old[cols], recent[cols]]).sort_index()


def weights(frame, target, *, balance_by="가수ID"):
    """Balance groups before weighting by performance time and context."""
    distance = (
        abs(frame.러닝타임 - target.러닝타임) / 30
        + abs(frame.종료시 - target.종료시) / 1.5
        + abs(frame.주변행사수 - target.주변행사수) / 2
        + abs(
            np.maximum(frame.토요일, frame.일요일공휴일)
            - max(target.토요일, target.일요일공휴일)
        )
        * 0.5
        + (frame.유형표시 != target.유형표시) * 0.5
    )
    repeats = frame.groupby(balance_by)[balance_by].transform("size").to_numpy()
    w = np.exp2(-distance.to_numpy(dtype=float)) / repeats
    return w / w.sum()


def extension_score(records, target):
    if records.empty:
        return 0.5
    distance = (
        abs(records.러닝타임 - target.러닝타임) / 30
        + (records.유형표시 != target.유형표시) * 0.5
    )
    # Each artist contributes at most one vote before similarity weighting; add a neutral pair of prior votes.
    w = (
        np.exp2(-distance.to_numpy(dtype=float))
        / records.groupby("가수ID").가수ID.transform("size").to_numpy()
    )
    return (1 + w @ records.지연30분이상.to_numpy(dtype=float)) / (2 + w.sum())


def decision(standard, delayed, peaks, neighbor_weights, probability):
    peak0, peak1 = int(np.argmax(standard)) * 5, int(np.argmax(delayed)) * 5
    gain = float(neighbor_weights @ (abs(peaks - peak0) - abs(peaks - peak1)))
    return bool(peak1 > peak0 and probability >= 0.5 and gain > 0), gain


def scale_to_total(curve, total):
    if (
        not np.isfinite(total)
        or total < 0
        or not np.all(np.isfinite(curve))
        or curve.sum() <= 0
    ):
        raise ValueError("곡선 또는 독립총량 오류")
    return curve * (total / curve.sum())


class InsufficientHistory(ValueError):
    """The main curve cannot yet be fitted with qualified prior performances."""


class ParkingData:
    def __init__(self, early_years=(), *, early_shape=False, returning_history=False):
        self.returning_history = returning_history
        if early_shape and not early_years:
            raise ValueError("5분 곡선에 추가할 연도를 지정하세요.")
        self.early_shape = early_shape
        self.meta = pd.read_csv(e.INPUT / "전체공연_학습판정.csv", index_col="공연일")
        train, test = (
            pd.read_csv(e.INPUT / f, index_col="공연일").sort_index()
            for f in ["공연별_학습입력.csv", "공연별_검증입력.csv"]
        )
        e.history.check_inputs(train, test, self.meta)
        cols = ["가수ID", "투어ID", *b.BASE]
        self.train, self.test = train[cols].copy(), test[cols].copy()
        for f in [self.train, self.test]:
            f["유형표시"] = self.meta.loc[f.index, "공연명"].map(show_kind)
        self.end_records = sources(self.meta)
        self.end_records = self.end_records[
            (
                ~self.end_records.가수ID.isin(test.가수ID)
                & ~self.end_records.투어ID.isin(test.투어ID)
            )
            | (returning_history & (self.end_records.index < "2025-01-01"))
        ]
        self.traffic = pd.read_csv(
            e.INPUT / "차량_5분_2024_2025.csv.gz",
            index_col=0,
            parse_dates=True,
            usecols=["시각_KST", "출차", "입차기준일수록"],
        )
        self.traffic = self.traffic.loc[self.traffic.index < b.CUT]
        self.available = pd.to_datetime(
            self.meta.loc[train.index, "종료"]
        ) + pd.Timedelta(hours=3)
        self.curves = pd.read_csv(e.INPUT / "학습용_5분곡선.csv").pivot(
            index="공연일", columns="종료후_분", values="출차_대"
        )

        if early_years:
            self.add_early_years(early_years)
            if early_shape or returning_history:
                traffic = pd.read_csv(
                    EARLY_PARKING / "차량_5분_2022_2023.csv.gz",
                    index_col=0,
                    parse_dates=True,
                    usecols=["시각_KST", "출차", "입차기준일수록"],
                )
                known = traffic.입차기준일수록.resample("D").first()
                known = known & known.shift(1, fill_value=False)
                traffic["입차기준일수록"] = known.reindex(
                    traffic.index.normalize()
                ).to_numpy()
                self.traffic = pd.concat(
                    [traffic, self.traffic], verify_integrity=True
                ).sort_index()

        if returning_history:
            years = {*early_years, 2024}
            features = pd.read_csv(
                RETURNING / "추가_공연별학습입력.csv", index_col="공연일"
            )
            features = features.loc[
                features.index.str[:4].astype(int).isin(years), self.train.columns
            ]
            meta = pd.read_csv(RETURNING / "과거공연_검토.csv", index_col="공연일").loc[
                features.index
            ]
            if (
                not meta.판정.eq("학습").all()
                or (features.index >= "2025-01-01").any()
                or not (
                    features.가수ID.isin(test.가수ID)
                    | features.투어ID.isin(test.투어ID)
                    | meta.KOPIS_ID.isin(test.투어ID)
                ).all()
            ):
                raise ValueError("이전 연도 가수·투어 학습 입력 오류")
            self.add_training_rows(RETURNING, features, meta)

    def add_early_years(self, years):
        if not set(years) <= {2022, 2023}:
            raise ValueError("추가 차량 연도는 2022·2023년만 지정할 수 있습니다.")
        features = pd.read_csv(
            EARLY_PARKING / "추가_공연별학습입력.csv", index_col="공연일"
        )
        features = features.loc[
            features.index.str[:4].astype(int).isin(years), self.train.columns
        ]
        meta = pd.read_csv(
            EARLY_PARKING / "공연일정_학습판정.csv", index_col="공연일"
        ).loc[features.index]
        if (
            not len(features)
            or not meta.판정.eq("학습").all()
            or features.가수ID.isin(self.test.가수ID).any()
            or features.투어ID.isin(self.test.투어ID).any()
            or meta.KOPIS_ID.isin(self.test.투어ID).any()
            or meta.공연명.str.contains(b.HELD_NAMES).any()
        ):
            raise ValueError("추가 연도 검증 가수·투어 분리 또는 학습일 확인 필요")
        self.add_training_rows(EARLY_PARKING, features, meta)

    def add_training_rows(self, directory, features, meta):
        if (
            features.index.has_duplicates
            or not features.index.equals(meta.index)
            or len(features.index.intersection(self.train.index.union(self.test.index)))
            or not features[["가수ID", "투어ID"]].equals(meta[["가수ID", "투어ID"]])
        ):
            raise ValueError("추가 학습 행 중복 또는 신원 불일치")
        curves = (
            pd.read_csv(directory / "추가_공연별5분출차.csv")
            .pivot(index="공연일", columns="종료후_분", values="출차_대")
            .loc[features.index]
        )
        if (
            list(curves.columns) != list(range(0, 180, 5))
            or curves.isna().any().any()
            or (curves < 0).any().any()
        ):
            raise ValueError("추가 연도 출차 관측 범위 불완전")
        self.curves = pd.concat(
            [curves, self.curves], verify_integrity=True
        ).sort_index()
        self.train = pd.concat(
            [features, self.train], verify_integrity=True
        ).sort_index()
        self.meta = pd.concat(
            [meta, self.meta.drop(index=meta.index, errors="ignore")],
            verify_integrity=True,
        ).sort_index()
        self.available = pd.concat(
            [pd.to_datetime(meta.종료) + pd.Timedelta(hours=3), self.available],
            verify_integrity=True,
        ).sort_index()

    @lru_cache(maxsize=20000)
    def window(self, time):
        return e.observed_window(self.traffic, time)

    @lru_cache(maxsize=4096)
    def background(self, day, offset=0.0):
        row = self.meta.loc[day]
        refs = pd.to_datetime(row.평시참조일.split("|"))
        if not (refs < min(pd.Timestamp(day), b.CUT)).all():
            raise ValueError(day)
        dt = pd.Timestamp(row.종료) - pd.Timestamp(day) + pd.Timedelta(minutes=offset)
        return np.mean([self.window(ref + dt) for ref in refs], axis=0)

    def future_reference_days(self, day, end):
        if (
            day in self.meta.index
            and pd.notna(self.meta.at[day, "평시참조일"])
            and pd.Timestamp(self.meta.at[day, "종료"]) == end
        ):
            return list(pd.to_datetime(self.meta.at[day, "평시참조일"].split("|")))
        # These dates have already passed the park's non-concert and vehicle-coverage checks.
        cutoff = min(pd.Timestamp(day), b.CUT)
        lists = self.meta.loc[
            self.train.index[self.available.lt(cutoff)], "평시참조일"
        ].dropna()
        allowed = {
            pd.Timestamp(ref)
            for refs in lists
            for ref in refs.split("|")
            if ref.startswith("2025-")
        }
        allowed_dates = {r.date() for r in allowed}
        dates = b.controls_for(
            pd.Timestamp(day).date(), end, allowed_dates, set(), reference_year=2025
        )
        if not dates:
            raise ValueError("확인된 비교일이 없어 평시5분_대를 직접 지정해야 합니다.")
        return list(pd.to_datetime(dates))

    def future_background(self, day, end):
        offset = end - pd.Timestamp(day)
        refs = self.future_reference_days(day, end)
        return np.mean([self.window(ref + offset) for ref in refs], axis=0)

    @lru_cache(maxsize=2048)
    def residual(self, day, offset):
        start = pd.Timestamp(self.meta.at[day, "종료"]) + pd.Timedelta(minutes=offset)
        return self.window(start) - self.background(day, offset)

    @lru_cache(maxsize=128)
    def fit_shape(self, dates, delay):
        sample = self.train.loc[list(dates)]
        y = np.stack([self.residual(ds, -delay) for ds in dates])
        return b.fit_weighted_ridge(
            sample[b.BASE].to_numpy(),
            y,
            e.history.artist_weights(sample).to_numpy(),
            b.BASE,
        )

    def total_options(self, past, target):
        """All candidates learn one scalar per historical concert, independently of the two curves."""
        totals = self.curves.loc[past.index].sum(axis=1)
        excess = (totals - past.평시출차).to_numpy()
        w = weights(past, target)
        order = np.argsort(excess)
        middle = min(np.searchsorted(np.cumsum(w[order]), 0.5), len(order) - 1)
        result = {
            "유사공연 중앙값": max(0.0, float(target.평시출차 + excess[order][middle]))
        }
        for label, frame in [
            ("2025 총량 회귀", past[past.index.str.startswith("2025")]),
            ("전체 총량 회귀", past),
        ]:
            model = b.fit_weighted_ridge(
                frame[b.BASE].to_numpy(),
                totals.loc[frame.index].to_numpy()[:, None],
                e.history.artist_weights(frame).to_numpy(),
                b.BASE,
            )
            x = target[b.BASE].to_numpy(dtype=float)
            x = np.where(np.isfinite(x), x, model["median"])
            predicted = (x - model["mean"]) / model["scale"] @ model["coef"] + model[
                "intercept"
            ]
            result[label] = max(0.0, float(predicted[0]))
        return result

    def matches(self, rows, target):
        # A park notice and KOPIS can assign different IDs to the same production.
        # Only use an explicit catalogue crosswalk for a tour match.
        tour_ids = {target.투어ID, target.get("KOPIS_ID")}
        if (
            target.name in self.meta.index
            and self.meta.at[target.name, "투어ID"] == target.투어ID
        ):
            tour_ids.add(self.meta.at[target.name, "KOPIS_ID"])
        tour_ids = {t for t in tour_ids if pd.notna(t) and t}
        tours = rows.투어ID.isin(tour_ids) | self.meta.KOPIS_ID.reindex(
            rows.index
        ).isin(tour_ids)
        return rows.가수ID.eq(target.가수ID) | tours, tours

    def admissible(self, rows, day, target):
        if not self.returning_history:
            return rows.가수ID.ne(target.가수ID) & rows.투어ID.ne(target.투어ID)
        related, _ = self.matches(rows, target)
        return (~related) | (rows.index.str[:4] < day[:4])

    def artist_prediction(self, past, target, day, normal, pooled):
        related, tours = self.matches(past, target)
        earlier = past.index.str[:4] < day[:4]
        same_tour = tours & earlier
        selected = past[same_tour if same_tour.any() else related & earlier]
        audit = {
            "이전연도_같은가수일": "|".join(
                past.index[earlier & past.가수ID.eq(target.가수ID)]
            ),
            "이전연도_같은투어일": "|".join(past.index[same_tour]),
            "직접참조일": "|".join(selected.index),
            "공연이력가중치": 0.0,
        }
        if selected.empty:
            return pooled.copy(), audit
        # Give each production one vote before weighting the similarity of each performance.
        w = weights(selected, target, balance_by="투어ID")
        productions = selected.투어ID.nunique()
        share = productions / (productions + 2.0)
        audit["공연이력가중치"] = share
        counts = self.curves.loc[selected.index].to_numpy()
        background = np.stack([self.background(date) for date in selected.index])
        prior_curve = np.maximum(0.0, normal + w @ (counts - background))
        if prior_curve.sum() <= 0:
            prior_curve = pooled
        prior_total = max(
            0.0, normal.sum() + w @ (counts.sum(axis=1) - selected.평시출차.to_numpy())
        )
        total = (1 - share) * pooled.sum() + share * prior_total
        if pooled.sum() == 0:
            if prior_curve.sum() <= 0:
                return pooled.copy(), audit
            return scale_to_total(prior_curve, total), audit
        base_shape = pooled / pooled.sum()
        shape = (1 - share) * base_shape + share * (prior_curve / prior_curve.sum())
        return shape * total, audit

    @lru_cache(maxsize=64)
    def select_total(self, dates):
        """Replay the outer identity policy inside the earlier folds for total-model selection."""
        sample = self.train.loc[list(dates)]
        errors = []
        for day, target in sample[sample.index.str.startswith("2025")].iterrows():
            fold = sample[
                self.available.loc[sample.index].lt(pd.Timestamp(day))
                & self.admissible(sample, day, target)
            ]
            if fold.index.str.startswith("2025").sum() < 12:
                continue
            pred = self.total_options(fold, target)
            errors.append(
                {
                    "가수ID": target.가수ID,
                    **{
                        name: abs(val - self.curves.loc[day].sum())
                        for name, val in pred.items()
                    },
                }
            )
        if not errors:
            return "2025 총량 회귀", {}
        mae = pd.DataFrame(errors).groupby("가수ID").mean().mean().to_dict()
        return min(mae, key=mae.get), mae

    def predict(self, day, target, normal):
        cutoff = min(day, "2025-12-01")
        past = self.train[
            self.available.lt(pd.Timestamp(cutoff))
            & self.admissible(self.train, day, target)
        ]
        recent = past[past.index.str.startswith("2025")]
        audited = self.end_records[
            self.end_records.사용가능일.lt(cutoff)
            & self.end_records.index.to_series().lt(cutoff)
            & self.admissible(self.end_records, day, target)
        ]
        current = audited[audited.index.isin(recent.index)]
        med = current.groupby("가수ID").공지대비지연_분.median()
        if len(med) < 2 or len(recent) < 12:
            raise InsufficientHistory("공연 이전에 확보된 참고 회차 부족")
        delay = float(med.median())
        shape_dates = recent.index
        if self.early_shape:
            # Preserve the original exclusion of 2024 from shape fitting for a paired year-addition test.
            shape_dates = past.index[~past.index.str.startswith("2024")]
        shape_ids = tuple(shape_dates)
        c0, c1 = (
            b.ridge_curve(self.fit_shape(shape_ids, offset), target, normal)
            for offset in (0.0, delay)
        )
        # Pool previously held concerts for timing and demand; baseline shape/shift stay on their original 2025 training set.
        w = weights(past, target)
        peaks = self.curves.loc[past.index].idxmax(axis=1).to_numpy()
        p = extension_score(audited, target)
        use, gain = decision(c0, c1, peaks, w, p)
        use25, _ = decision(c0, c1, peaks, w, extension_score(current, target))
        total_name, inner_scores = self.select_total(tuple(past.index))
        all_totals = self.total_options(past, target)
        total = all_totals[total_name]
        chosen = c1 if use else c0
        forecasts = {
            BASE: c0,
            ALWAYS: c1,
            GATE: chosen,
            TOTAL: scale_to_total(c0, total),
            JOINT: scale_to_total(chosen, total),
            ONLY25: scale_to_total(c1 if use25 else c0, total),
            RECENT_VOLUME: scale_to_total(chosen, all_totals["2025 총량 회귀"]),
        }
        audit = dict(
            지연선택=use,
            과거종료근거제외시선택=use25,
            장기화점수=p,
            지연예상피크이득_분=gain,
            보정후보_분=delay,
            독립3시간총량_대=total,
            독립총량방법=total_name,
            총량후보_내부가수평균오차=json.dumps(inner_scores, ensure_ascii=False),
            총량후보_예측=json.dumps(all_totals, ensure_ascii=False),
            종료근거수=len(audited),
            형상학습일=len(shape_ids),
            출차참조일=len(past),
            참조가수수=past.가수ID.nunique(),
            학습일="|".join(past.index),
            종료근거일="|".join(audited.index),
        )
        if self.returning_history:
            forecasts[ARTIST_CURVE], history_audit = self.artist_prediction(
                past, target, day, normal, forecasts[JOINT]
            )
            audit.update(history_audit)
            audit["가수보정3시간총량_대"] = float(forecasts[ARTIST_CURVE].sum())
        return forecasts, audit


def backtest():
    OUT.mkdir(parents=True, exist_ok=True)
    data = ParkingData()
    data.end_records.to_csv(OUT / "종료근거.csv", encoding="utf-8-sig")
    rows = []
    audits = []
    for split, frame in [
        ("12월이전", data.train.loc["2025-09-13":"2025-11-30"]),
        ("12월", data.test),
    ]:
        for day, target in frame.iterrows():
            pred, audit = data.predict(day, target, data.background(day))
            audits.append(
                dict(
                    검증=split,
                    공연일=day,
                    가수ID=target.가수ID,
                    투어ID=target.투어ID,
                    **audit,
                )
            )
            end = pd.Timestamp(data.meta.at[day, "종료"])
            rows += [
                dict(
                    검증=split,
                    공연일=day,
                    가수ID=target.가수ID,
                    종료후_분=i * 5,
                    시각_KST=end + i * e.STEP,
                    **{m: c[i] for m, c in pred.items()},
                )
                for i in range(36)
            ]
    rows = pd.DataFrame(rows)
    pd.DataFrame(audits).to_csv(
        OUT / "회차별_선택근거.csv", index=False, encoding="utf-8-sig"
    )
    rows.to_csv(OUT / "사전예측.csv", index=False, encoding="utf-8-sig")
    # December observations enter only after the decision, total and all curves are frozen.
    obs = pd.read_csv(e.INPUT / "검증_관측과예측.csv").set_index(
        ["공연일", "종료후_분"]
    )
    valid = rows[rows.검증.eq("12월")].set_index(["공연일", "종료후_분"])
    np.testing.assert_allclose(
        valid[BASE], obs.loc[valid.index, b.REG25], rtol=0, atol=1e-8
    )
    dayscores = []
    for day, group in rows.groupby("공연일"):
        if list(group.종료후_분) != list(range(0, 180, 5)):
            raise ValueError(day)
        actual = (
            obs.loc[day, "관측출차_대"].to_numpy()
            if day in data.test.index
            else data.curves.loc[day].to_numpy()
        )
        rows.loc[group.index, "실측출차_대"] = actual
        for name in METHODS:
            dayscores.append(
                dict(
                    공연일=day,
                    가수ID=group.가수ID.iloc[0],
                    검증=group.검증.iloc[0],
                    방법=name,
                    예정근거=data.meta.at[day, "종료근거"],
                    관측피크_분=5 * int(np.argmax(actual)),
                    **b.m.score_arrays(
                        pd.Timestamp(data.meta.at[day, "종료"]),
                        actual,
                        group[name].to_numpy(),
                    ),
                )
            )
    rows.to_csv(OUT / "관측과예측.csv", index=False, encoding="utf-8-sig")
    table = pd.DataFrame(dayscores)
    table.to_csv(OUT / "회차별_오차.csv", index=False, encoding="utf-8-sig")
    dec = table[table.검증.eq("12월")]
    primary = dec[dec.예정근거.ne(b.ASSUMED)]
    late = float(
        data.curves.loc[data.train.index.str.startswith("2025")]
        .idxmax(axis=1)
        .quantile(0.75)
    )
    summaries = []
    for label, part in [
        ("12월_공지", primary),
        ("12월_늦은피크", primary[primary.관측피크_분.ge(late)]),
        ("성시경", primary[primary.가수ID.eq("성시경")]),
        ("12월_전체", dec),
        ("12월이전", table[table.검증.eq("12월이전")]),
    ]:
        for key, g in part.groupby("방법"):
            for weight, v in [
                ("회차", g[e.METRICS]),
                ("가수", g.groupby("가수ID")[e.METRICS].mean()),
            ]:
                summaries.append(
                    dict(
                        범위=label,
                        방법=key,
                        가중=weight,
                        회차=len(g),
                        가수=g.가수ID.nunique(),
                        **v.mean(),
                    )
                )
    pd.DataFrame(summaries).to_csv(
        OUT / "비교요약.csv", index=False, encoding="utf-8-sig"
    )


def plot_december():
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager

    for font in (
        "Apple SD Gothic Neo",
        "Noto Sans CJK KR",
        "Malgun Gothic",
        "NanumGothic",
    ):
        if any(f.name == font for f in font_manager.fontManager.ttflist):
            plt.rcParams["font.family"] = font
            break
    plt.rcParams["axes.unicode_minus"] = False
    table = pd.read_csv(OUT / "회차별_오차.csv").query('검증=="12월"')
    baseline = table[table.방법 == BASE].set_index("공연일")
    new = table[table.방법 == JOINT].set_index("공연일").loc[baseline.index]
    audit = pd.read_csv(OUT / "회차별_선택근거.csv").set_index("공연일").loc[new.index]
    labels = [
        f"{day[5:].replace('-', '/')}   {row.가수ID}" for day, row in new.iterrows()
    ]
    y = np.arange(len(labels))
    fig, axes = plt.subplots(1, 2, figsize=(10.0, 5.5), sharey=True)
    for ax, title, xlab, x0, x1 in [
        (
            axes[0],
            "출차 피크 시각 오차",
            "분   (음수 = 실제보다 일찍 예측)",
            baseline.첫피크예측빼기관측_분,
            new.첫피크예측빼기관측_분,
        ),
        (
            axes[1],
            "3시간 총출차 대수 오차",
            "대   (음수 = 실제보다 적게 예측)",
            baseline.예측3시간_대 - baseline.관측3시간_대,
            new.예측3시간_대 - new.관측3시간_대,
        ),
    ]:
        ax.hlines(
            y, np.minimum(x0, x1), np.maximum(x0, x1), color="#acb8c0", linewidth=1.4
        )
        ax.scatter(
            x0,
            y,
            s=65,
            facecolors="white",
            edgecolors="#737e87",
            label="기존",
            zorder=3,
        )
        ax.scatter(
            x1, y, s=20, color="#007c82", label="공연 전 선택 + 독립 총량", zorder=4
        )
        ax.axvline(0, color="#535e68", lw=0.9)
        ax.set_title(title, loc="left", fontsize=13)
        ax.set_xlabel(xlab, fontsize=10)
        ax.spines[["left", "top", "right"]].set_visible(False)
        ax.tick_params(axis="y", length=0)
        ax.grid(axis="x", alpha=0.15)
    axes[0].set_yticks(
        y,
        [
            lab + ("  *" if enabled else "")
            for lab, enabled in zip(labels, audit.지연선택, strict=True)
        ],
    )
    axes[0].invert_yaxis()
    fig.suptitle(
        "2025년 12월 공연별 예측 오차",
        x=0.12,
        y=0.98,
        ha="left",
        fontsize=17,
        fontweight="bold",
    )
    fig.legend(
        *axes[0].get_legend_handles_labels(),
        loc="upper right",
        bbox_to_anchor=(0.97, 0.98),
        frameon=False,
        ncols=2,
    )
    fig.text(
        0.12,
        0.027,
        "* 지연 보정을 선택한 날. DAY6 3회는 예정 러닝타임을 120분으로 가정했다.",
        fontsize=9,
    )
    fig.subplots_adjust(left=0.16, right=0.97, top=0.84, bottom=0.17, wspace=0.23)
    fig.savefig(OUT / "12월_공연별_오차.png", dpi=150, facecolor="white")
    plt.close(fig)


def show_inputs(show, data):
    day = pd.Timestamp(show["공연일"]).normalize()
    start = pd.Timestamp(f"{day.date()} {show['시작_KST']}")
    minutes = float(show["러닝타임"])
    if (
        not 0 < minutes < 1440
        or not np.isfinite(show["주변행사수"])
        or not 0 <= show["주변행사수"]
        or not isinstance(show["공휴일"], bool)
    ):
        raise ValueError("러닝타임·주변행사수·공휴일 입력 확인 필요")
    end = start + pd.Timedelta(minutes=minutes)
    if end.minute % 5 or end.second:
        raise ValueError("예정 종료는 5분 경계여야 합니다.")
    bg = (
        np.asarray(show["평시5분_대"], dtype=float)
        if "평시5분_대" in show
        else data.future_background(str(day.date()), end)
    )
    if bg.shape != (36,) or not np.isfinite(bg).all() or (bg < 0).any():
        raise ValueError("평시 36구간 확인 필요")
    angle = 2 * np.pi * day.dayofyear / 365.25
    target = pd.Series(
        {
            **show,
            "가수ID": b.u.artist_id(show["가수ID"]),
            "시작시": (start - day).total_seconds() / 3600,
            "종료시": (end - day).total_seconds() / 3600,
            "평시출차": bg.sum(),
            "토요일": int(day.weekday() == 5),
            "일요일공휴일": int(day.weekday() == 6 or show["공휴일"]),
            "기온_전날예보": show.get("기온_전날예보", np.nan),
            "강수_전날예보": show.get("강수_전날예보", np.nan),
            "계절sin": np.sin(angle),
            "계절cos": np.cos(angle),
            "유형표시": show_kind(show["공연명"]),
        }
    )
    target.name = str(day.date())
    if not target.가수ID or not str(target.투어ID).strip():
        raise ValueError("가수와 투어ID를 입력하세요.")
    return str(day.date()), end, target, bg


def show_result(day, end, method, curve, audit):
    if len(curve) != 36 or not np.isfinite(curve).all() or (curve < 0).any():
        raise ValueError("출차 예측 범위를 확인하세요.")
    return {
        "공연일": day,
        "방법": method,
        "선택": audit,
        "피크구간시작_KST": str(end + int(np.argmax(curve)) * e.STEP),
        "예정종료_KST": str(end),
        "5분출차_대": curve.tolist(),
        "3시간총출차_대": float(curve.sum()),
    }


def default_show(show):
    if __package__:
        from . import parking_context as context
    else:
        import parking_context as context
    data = context.m.ParkingData((2022, 2023), returning_history=True)
    use_2019 = show.get("2019년차량학습", False)
    if not isinstance(use_2019, bool):
        raise ValueError("2019년차량학습에는 true 또는 false를 지정하세요.")
    archive = context.archived_context()
    if use_2019:
        archive = context.add_2019_history(data, archive, (7, 10, 11))
    day, end, target, bg = show_inputs(show, data)
    intake_ready = show.get("입차보정준비", False)
    if not isinstance(intake_ready, bool):
        raise ValueError("입차보정준비에는 true 또는 false를 지정하세요.")
    if use_2019:
        data = context.exclude(data, target)
    features = context.context_for_show(archive, day, target, end)
    curves, audit = context.forecasts(data, archive, day, target, bg, features)
    audit["공연전_변수"] = {
        k: float(v) if pd.notna(v) else None for k, v in features.items()
    }
    method = context.BOTH
    if use_2019:
        method += " (2019년 7·10·11월, 동일 가수·투어 제외)"
        audit["추가2019참조일"] = "|".join(
            ds for ds in audit["추가변수_참조일"].split("|") if ds.startswith("2019-")
        )
    result = show_result(day, end, method, curves[context.BOTH], audit)
    result.update(
        가수ID=target.가수ID, 투어ID=target.투어ID, 시작_KST=f"{day} {show['시작_KST']}"
    )
    audit["주변예정종료_KST"] = features.attrs["주변예정종료_KST"]
    refs = [] if "평시5분_대" in show else data.future_reference_days(day, end)
    audit["평시참조일"] = "|".join(str(d.date()) for d in refs)
    audit["평시비교"] = (
        "입력값"
        if not refs
        else (
            "같은 요일"
            if all(d.weekday() == pd.Timestamp(day).weekday() for d in refs)
            else "같은 주말·평일"
            if all(
                (d.weekday() >= 5) == (pd.Timestamp(day).weekday() >= 5) for d in refs
            )
            else "확인된 비공연일"
        )
    )
    result["평시5분_대"] = bg.tolist()
    result["보정전_61회조합_5분출차_대"] = curves[context.BASE].tolist()
    if intake_ready:
        if __package__:
            from . import parking_intake as intake
        else:
            import parking_intake as intake
        start = pd.Timestamp(f"{day} {show['시작_KST']}")
        normal = show.get("평시2시간입차_대")
        intake_refs = (
            [] if normal is not None else (refs or data.future_reference_days(day, end))
        )
        result["입차보정_준비"] = intake.prepare(
            data, day, target, start, intake_refs, normal
        )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--show",
        type=Path,
        help="공연일·가수ID·투어ID·공연명·시작_KST·러닝타임·주변행사수·공휴일을 담은 JSON",
    )
    parser.add_argument("--out", type=Path, help="새 공연 예측을 저장할 JSON")
    parser.add_argument(
        "--early-years",
        nargs="+",
        type=int,
        choices=[2022, 2023],
        help="새 공연 예측에 추가할 검증된 차량 자료 연도",
    )
    parser.add_argument(
        "--early-shape", action="store_true", help="추가 연도를 5분 곡선 회귀에도 사용"
    )
    parser.add_argument(
        "--returning-history",
        action="store_true",
        help="예측 연도보다 앞선 동일 가수·투어의 출차 곡선 사용",
    )
    parser.add_argument(
        "--legacy", action="store_true", help="61회 조합 도입 전 예측을 재현"
    )
    parser.add_argument(
        "--include-2019",
        action="store_true",
        help="2019년 차량 학습을 추가하고 같은 가수·투어를 제외한 모델로 예측",
    )
    args = parser.parse_args()
    if args.include_2019 and (
        not args.show
        or args.legacy
        or args.early_years
        or args.returning_history
        or args.early_shape
    ):
        parser.error("--include-2019는 기본 모델의 --show 예측에서 사용하세요.")
    if args.returning_history and not args.show:
        parser.error(
            "같은 가수 비교는 python -m validation.returning_parking 으로 실행하세요."
        )
    if args.returning_history and args.early_years is None:
        args.early_years = (2022, 2023)
    if args.early_shape and not args.early_years:
        parser.error("--early-shape에는 --early-years가 필요합니다.")
    if args.early_years and not args.show:
        parser.error(
            "연도 추가 비교는 python -m validation.compare_early_parking 으로 실행하세요."
        )
    if args.show:
        if not args.out:
            parser.error("--show에는 --out이 필요합니다")
        show = json.loads(args.show.read_text())
        if args.include_2019:
            show["2019년차량학습"] = True
        legacy = args.legacy or args.returning_history or args.early_years is not None
        if legacy:
            data = ParkingData(
                args.early_years,
                early_shape=args.early_shape,
                returning_history=args.returning_history,
            )
            day, end, target, bg = show_inputs(show, data)
            pred, audit = data.predict(day, target, bg)
            name = ARTIST_CURVE if args.returning_history else JOINT
            result = show_result(day, end, name, pred[name], audit)
        else:
            result = default_show(show)
        args.out.write_text(
            json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
        )
    else:
        backtest()
        plot_december()
