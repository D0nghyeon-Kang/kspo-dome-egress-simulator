"""Backtest notice-based corrections to the two-stage KSPO parking peak forecast."""

import argparse
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd

from . import two_stage_parking_peak as base

RAW = base.model.e.RAW
OUT = base.paired.ROOT / "연말기념_마지막회차_검증"
FLAGS = ["연말공지", "기념공지", "서울연속공연마지막", "투어최종회차공지"]
BASE, EXACT, FULL = "기존 두 단계", "사전특성·기존 종료기록", "사전특성·2022 근거 포함"
LONG = 60


def occasion(title, start, first=None, last=None, anniversary=False, tour_finale=False):
    if (first is None) != (last is None):
        raise ValueError("서울 일정의 첫 회차와 마지막 회차를 함께 입력하세요.")
    if first is not None and not first <= start <= last:
        raise ValueError("공연 시작이 공지된 회차 범위를 벗어났습니다.")
    last_session = last is not None and start == last
    explicit_final = bool(
        re.search(
            r"(?:tour|투어).*(?:\bfinal(?:e)?\b(?!\s+edition)|피날레|파이널)",
            title,
            re.I,
        )
    )
    return {
        "연말공지": bool(re.search(r"연말|year[ -]?end", title, re.I)),
        "기념공지": anniversary
        or bool(re.search(r"\d+\s*주년|anniversary", title, re.I)),
        "서울연속공연마지막": last_session and first < last,
        "투어최종회차공지": last_session and (tour_finale or explicit_final),
    }


def load():
    scores, targets, original = base.load_data()
    notices = pd.read_csv(RAW / "parking_occasion_notices.csv").set_index("행사별칭")
    prior = pd.read_csv(RAW / "history_2022_2023/overrun_sources.csv").set_index(
        "공연일"
    )
    if not notices.index.is_unique or not prior.index.is_unique:
        raise ValueError("공연별 공지 또는 과거 종료 근거 중복")
    evidence = original[
        ["가수ID", "투어ID", "행사별칭", "종료가용일", "지연_분"]
    ].copy()
    evidence["기록종류"] = "종료시각"
    for day, row in prior.loc[~prior.index.isin(evidence.index)].iterrows():
        notice_id = f"KSPO-{row.행사ID}"
        # Read the announced duration from the same park source as the baseline.
        old_meta = base.model.EARLY / "calendar" / (day[:7].replace("-", "") + ".json")
        notice = next(
            r
            for group in json.loads(old_meta.read_text())
            for r in group
            if int(r["evtSeq"]) == row.행사ID
        )
        duration = base.model.b.duration(notice["ndTm"])
        if pd.isna(row.기록소요_분) or not duration:
            raise ValueError(f"시간 근거 없음 {day}")
        evidence.loc[day] = [
            row.가수ID,
            notice_id,
            notice_id,
            row.사용가능일,
            row.기록소요_분 - duration,
            "하한" if "하한" in row.근거형태 else "근사",
        ]
    for day, row in evidence.iterrows():
        n = notices.loc[row.행사별칭]
        if n.사전근거확보가능일 >= day:
            raise ValueError(f"공연 전에 공개된 일정 필요 {day}")
        first, last = pd.Timestamp(n.서울첫시작_KST), pd.Timestamp(n.서울마지막시작_KST)
        start = (
            pd.Timestamp(original.at[day, "시작"])
            if day in targets.index
            else pd.Timestamp(day + " " + prior.at[day, "시작"])
        )
        flags = occasion(
            n.공연명, start, first, last, bool(n.기념공지), bool(n.투어피날레공지)
        )
        for key, value in flags.items():
            evidence.loc[day, key] = int(value)
        evidence.loc[day, "공지확인가능일"] = n.사전근거확보가능일
        evidence.loc[day, "종료근거URL"] = (
            scores.at[day, "종료출처URL"]
            if day in scores.index
            else prior.at[day, "관람기록URL"]
        )
    return (
        scores,
        targets.join(evidence[FLAGS]),
        original,
        evidence.sort_index(),
        notices,
    )


def fit_offsets(refs, reference_delay):
    """Artist-balanced ridge around the current delay, one unit of shrinkage per flag.

    A right-censored historical duration penalizes only forecasts below its bound.
    """
    x = refs[FLAGS].to_numpy(dtype=float)
    w = 1 / refs.groupby("가수ID").가수ID.transform("size").to_numpy(dtype=float)
    y = refs.지연_분.to_numpy(dtype=float) - reference_delay
    lower = refs.기록종류.eq("하한").to_numpy()
    beta = np.zeros(len(FLAGS))
    step = 1.0 / (1.0 + np.linalg.eigvalsh(x.T @ (w[:, None] * x))[-1])
    for _ in range(1000):
        residual = x @ beta - y
        residual[lower] = np.minimum(0, residual[lower])
        delta = step * (x.T @ (w * residual) + beta)
        beta -= delta
        if np.max(np.abs(delta)) < 1e-9:
            return beta
    raise RuntimeError("연장 보정 계수가 수렴하지 않았습니다.")


def corrected(history, target, cutoff, baseline, exact_only=False):
    refs = base.training_rows(history, target, "종료", cutoff)
    if exact_only:
        refs = refs[refs.기록종류.eq("종료시각")]
    beta = fit_offsets(refs, baseline["예측지연_분"])
    delay = base.five(
        baseline["예측지연_분"] + np.dot(target[FLAGS].astype(float), beta)
    )
    end = baseline["예정종료_KST"] + delay * base.MINUTE
    return dict(
        예측지연_분=delay,
        장기화예측=delay >= LONG,
        예측종료_KST=end,
        예측피크_KST=end + baseline["예측간격_분"] * base.MINUTE,
        예측간격_분=baseline["예측간격_분"],
        보정학습일="|".join(refs.index),
        **{f"{f}_계수분": round(float(b), 3) for f, b in zip(FLAGS, beta)},
    )


def evaluate(scores, targets, original, evidence):
    rows = []
    for day, t in targets.iterrows():
        truth = scores.loc[day]
        actual = pd.Timestamp(truth.확인또는환산종료_KST)
        peak = pd.Timestamp(truth.관측피크_KST)
        for split, cutoff in [(base.PAST, day), (base.GROUP, None)]:
            old = base.predict(original, t, t.예정종료_KST, cutoff)
            baseline = dict(
                예측지연_분=old["예측지연_분"],
                장기화예측=old["예측지연_분"] >= LONG,
                예측종료_KST=old["예측종료_KST"],
                예측피크_KST=old["두단계피크_KST"],
                예측간격_분=old["예측간격_분"],
                보정학습일="",
            )
            for name, pred in [
                (BASE, baseline),
                (EXACT, corrected(evidence, t, cutoff, old, True)),
                (FULL, corrected(evidence, t, cutoff, old)),
            ]:
                err_end = int((pred["예측종료_KST"] - actual) / base.MINUTE)
                err_peak = int((pred["예측피크_KST"] - peak) / base.MINUTE)
                rows.append(
                    dict(
                        검증=split,
                        방법=name,
                        공연일=day,
                        가수=truth.가수,
                        투어ID=t.투어ID,
                        **{f: int(t[f]) for f in FLAGS},
                        **pred,
                        기존종료학습일=old["종료학습일"],
                        간격학습일=old["간격학습일"],
                        예정종료_KST=t.예정종료_KST,
                        실제종료_KST=actual,
                        실측피크_KST=peak,
                        실제지연_분=truth.종료지연_분,
                        장기화실측=truth.종료지연_분 >= LONG,
                        종료오차_분=err_end,
                        피크오차_분=err_peak,
                        종료절대오차감소_분=abs(
                            int((baseline["예측종료_KST"] - actual) / base.MINUTE)
                        )
                        - abs(err_end),
                        피크절대오차감소_분=abs(
                            int((baseline["예측피크_KST"] - peak) / base.MINUTE)
                        )
                        - abs(err_peak),
                    )
                )
    return pd.DataFrame(rows)


def summarize(rows):
    summary = []
    for (split, name), g in rows.groupby(["검증", "방법"], sort=False):
        y, p = g.장기화실측, g.장기화예측
        record = dict(
            검증=split,
            방법=name,
            회차=len(g),
            장기화적중=int((p & y).sum()),
            오경보=int((p & ~y).sum()),
            놓침=int((~p & y).sum()),
            정상적중=int((~p & ~y).sum()),
        )
        for part in ["종료", "피크"]:
            err, gain = g[part + "오차_분"].abs(), g[part + "절대오차감소_분"]
            record.update(
                {
                    part + "_평균절대오차_분": err.mean(),
                    part + "_평균감소_분": gain.mean(),
                    part + "_가수균등오차_분": err.groupby(g.가수).mean().mean(),
                    part + "_개선": int((gain > 0).sum()),
                    part + "_동일": int((gain == 0).sum()),
                    part + "_악화": int((gain < 0).sum()),
                }
            )
        summary.append(record)
    return pd.DataFrame(summary)


def sensitivity(scores, targets, original, evidence, rows):
    # The February encore belonged to an anniversary project, but the
    # advance ticket notice did not itself label this engagement an anniversary.
    broader_targets, broader_evidence = targets.copy(), evidence.copy()
    for frame in (broader_targets, broader_evidence):
        frame.loc[frame.행사별칭.eq("KSPO-4923"), "기념공지"] = 1
    variants = {
        "윤하 앵콜도 기념공연에 포함": evaluate(
            scores, broader_targets, original, broader_evidence
        ),
        "종료 지연 하한 기록 제외": evaluate(
            scores, targets, original, evidence[evidence.기록종류.ne("하한")]
        ),
        "성시경을 제외한 10회에서 채점": rows[rows.가수.ne("성시경")],
    }
    return pd.concat(
        [
            summarize(v[v.방법.isin([BASE, FULL])]).assign(조건=k)
            for k, v in variants.items()
        ],
        ignore_index=True,
    )


def predict_show(show, original, evidence, notices, as_of=None):
    start = pd.Timestamp(f"{show['공연일']} {show['시작_KST']}")
    cutoff = min(
        start.date(),
        pd.Timestamp.now(tz="Asia/Seoul").date(),
        pd.Timestamp(as_of).date() if as_of else start.date(),
    ).isoformat()
    tour = show["투어ID"].strip()
    artist = base.model.b.u.artist_id(show["가수ID"])
    alias = show.get("행사별칭", tour)
    # Look up a notice for every night in its published run, including unscored nights.
    matches = evidence[(evidence.가수ID == artist) & (evidence.투어ID == tour)]
    for candidate in matches.행사별칭.unique():
        n = notices.loc[candidate]
        if n.사전근거확보가능일 <= cutoff and pd.Timestamp(
            n.서울첫시작_KST
        ) <= start <= pd.Timestamp(n.서울마지막시작_KST):
            alias = candidate
            break
    if alias in notices.index and notices.at[alias, "사전근거확보가능일"] <= cutoff:
        n = notices.loc[alias]
        if not evidence.loc[evidence.행사별칭.eq(alias), "가수ID"].eq(artist).any():
            raise ValueError("공지와 공연의 가수 ID가 일치하지 않습니다.")
        flags = occasion(
            n.공연명,
            start,
            pd.Timestamp(n.서울첫시작_KST),
            pd.Timestamp(n.서울마지막시작_KST),
            bool(n.기념공지),
            bool(n.투어피날레공지),
        )
    else:

        def stamp(key):
            return pd.Timestamp(show[key]) if show.get(key) else None

        for key in ["기념공지", "투어피날레공지"]:
            if key in show and not isinstance(show[key], bool):
                raise ValueError(f"{key}는 true 또는 false로 입력하세요.")
        flags = occasion(
            show["공연명"],
            start,
            stamp("서울첫시작_KST"),
            stamp("서울마지막시작_KST"),
            show.get("기념공지", False),
            show.get("투어피날레공지", False),
        )
    target = pd.Series(dict(가수ID=artist, 투어ID=tour, 행사별칭=alias, **flags))
    old = base.predict_show({**show, "행사별칭": alias}, original, cutoff)
    return {
        **flags,
        "기존예측종료_KST": old["예측종료_KST"],
        "기존예측피크_KST": old["두단계피크_KST"],
        **corrected(evidence, target, cutoff, old),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--show", type=Path, help="공연 전 일정 JSON")
    parser.add_argument("--as-of", help="사전 예측 날짜 (KST)")
    args = parser.parse_args()
    scores, targets, original, evidence, notices = load()
    if args.show:
        result = predict_show(
            json.loads(args.show.read_text(encoding="utf-8-sig")),
            original,
            evidence,
            notices,
            args.as_of,
        )
        print(json.dumps(result, ensure_ascii=False, default=str, indent=2))
        return
    if args.as_of:
        parser.error("--as-of에는 --show가 필요합니다.")
    rows = evaluate(scores, targets, original, evidence)
    summary = summarize(rows)
    OUT.mkdir(exist_ok=True)
    for name, frame in [
        ("공연별_비교", rows),
        ("요약", summary),
        ("민감도", sensitivity(scores, targets, original, evidence, rows)),
        (
            "사전특성과_학습근거",
            evidence.reset_index().merge(
                notices.reset_index(),
                on="행사별칭",
                suffixes=("", "_공지"),
                validate="many_to_one",
            ),
        ),
    ]:
        frame.to_csv(OUT / (name + ".csv"), index=False, encoding="utf-8-sig")
    print(summary.round(2).to_string(index=False))


if __name__ == "__main__":
    main()
